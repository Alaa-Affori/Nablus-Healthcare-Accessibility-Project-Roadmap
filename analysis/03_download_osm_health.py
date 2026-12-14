"""
Step 4a - Download OSM healthcare data (+ context layers) for the approved study area + 3 km buffer.

Three raw downloads, each saved byte-for-byte as received, never overwritten:

  data/raw/osm/<date>/health/                 Overpass: healthcare + ambulance stations + hospital/clinic buildings
  data/raw/osm/<date>/settlement_context/     Overpass: named residential/place polygons, place nodes, admin_level=8 boundaries
                                              (candidates for the settlement context layer)
  data/raw/wikidata/<date>/                   Wikidata: 'instance of' (P31) claims for the wikidata IDs found on those candidates

Each folder gets: the exact query/request, the raw response, and download_manifest.json
(server, request time, OSM snapshot timestamp, counts, SHA-256, licence).

Run with QGIS's Python:
  C:\\Users\\hp\\AppData\\Local\\Programs\\OSGeo4W\\bin\\python-qgis-ltr.bat analysis\\03_download_osm_health.py
"""
import datetime as dt
import hashlib
import json
import sys
import time
from collections import Counter
from pathlib import Path

import requests

PROJECT = Path(__file__).resolve().parents[1]
HEADERS = {"User-Agent": "gis-student-research-script/0.1"}
SERVERS = ["https://overpass-api.de/api/interpreter",
           "https://overpass.private.coffee/api/interpreter",
           "https://overpass.kumi.systems/api/interpreter"]
# bbox of study_area_buffer_3km (EPSG:4326, S,W,N,E) padded by ~0.005 deg; exact clip happens in processing
BBOX = "32.143,35.161,32.294,35.361"

HEALTH_QUERY = f"""[out:json][timeout:300][bbox:{BBOX}];

// A. Main healthcare (nodes, ways, relations)
(
  nwr["amenity"~"^(hospital|clinic|doctors|dentist|pharmacy)$"];
  nwr["healthcare"];
)->.health;

// B. Emergency services (separate layer)
nwr["emergency"="ambulance_station"]->.ambulance;

// C. Context only: hospital/clinic building outlines (NOT facilities)
(
  way["building"~"^(hospital|clinic)$"];
  relation["building"~"^(hospital|clinic)$"];
)->.hc_buildings;

// D. Excluded categories (so they are captured even without healthcare=*)
nwr["amenity"~"^(nursing_home|social_facility)$"]->.excluded;

(.health; .ambulance; .hc_buildings; .excluded;);
out meta geom;
"""

SETTLEMENT_QUERY = f"""[out:json][timeout:300][bbox:{BBOX}];
(
  way["landuse"="residential"]["name"];
  relation["landuse"="residential"]["name"];
  way["place"]["name"];
  relation["place"]["name"];
  node["place"]["name"];
  relation["boundary"="administrative"]["admin_level"="8"];
);
out meta geom;
"""

OSM_LICENCE = ("OpenStreetMap data (c) OpenStreetMap contributors, available under the Open Database "
               "Licence (ODbL) 1.0 - https://www.openstreetmap.org/copyright")
WD_LICENCE = "Wikidata structured data is available under CC0 1.0 - https://www.wikidata.org/wiki/Wikidata:Licensing"


def sha256_bytes(b):
    return hashlib.sha256(b).hexdigest()


def run_overpass(query):
    last = None
    for attempt in range(3):
        for url in SERVERS:
            t0 = dt.datetime.now(dt.timezone.utc)
            try:
                r = requests.post(url, data={"data": query}, headers=HEADERS, timeout=400)
                if r.status_code != 200:
                    last = f"{url} HTTP {r.status_code}"; print("  retry:", last); continue
                d = json.loads(r.content)
                if d.get("remark"):
                    last = f"{url} remark: {d['remark']}"; print("  retry:", last); continue
                return url, t0, r, d
            except Exception as e:  # network/JSON error -> try next server
                last = f"{url} {type(e).__name__}: {e}"; print("  retry:", last)
            time.sleep(5)
        time.sleep(20)
    sys.exit(f"STOP: Overpass failed on all servers. Last error: {last}")


def fresh_dir(path):
    if path.exists() and any(path.iterdir()):
        sys.exit(f"STOP: {path} already contains files. Raw data is never overwritten.")
    path.mkdir(parents=True, exist_ok=True)
    return path


def tag_group_counts(elements):
    c = Counter()
    for e in elements:
        t = e.get("tags", {})
        if t.get("amenity") in ("hospital", "clinic", "doctors", "dentist", "pharmacy"):
            c[f"amenity={t['amenity']}"] += 1
        if "healthcare" in t:
            c["has healthcare=*"] += 1
        if t.get("emergency") == "ambulance_station":
            c["emergency=ambulance_station"] += 1
        if t.get("building") in ("hospital", "clinic"):
            c[f"building={t['building']}"] += 1
        if t.get("amenity") in ("nursing_home", "social_facility"):
            c[f"amenity={t['amenity']}"] += 1
    return dict(c)


def save_overpass(folder, query, purpose):
    print(f"Overpass: {purpose}")
    url, t0, r, d = run_overpass(query)
    # write the exact bytes that were sent (write_text would turn \n into \r\n on Windows and break the checksum)
    (folder / "query.overpassql").write_bytes(query.encode("utf-8"))
    (folder / "response_raw.json").write_bytes(r.content)          # byte-for-byte
    els = d.get("elements", [])
    manifest = {
        "purpose": purpose,
        "server": url,
        "request_time_utc": t0.isoformat(timespec="seconds"),
        "download_date": t0.date().isoformat(),
        "http_status": r.status_code,
        "osm_snapshot_timestamp": d.get("osm3s", {}).get("timestamp_osm_base"),
        "generator": d.get("generator"),
        "bbox_S_W_N_E": BBOX,
        "element_counts_by_type": dict(Counter(e["type"] for e in els)),
        "element_count_total": len(els),
        "tag_group_counts": tag_group_counts(els),
        "response_bytes": len(r.content),
        "sha256": {"response_raw.json": sha256_bytes(r.content),
                   "query.overpassql": sha256_bytes(query.encode("utf-8"))},
        "licence": OSM_LICENCE,
        "attribution": "(c) OpenStreetMap contributors",
    }
    (folder / "download_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("  ", json.dumps({k: manifest[k] for k in ("server", "osm_snapshot_timestamp", "element_counts_by_type", "tag_group_counts")}, ensure_ascii=False))
    return d


def wikidata_entities(ids, props, folder, stem):
    """Fetch entities in batches of 50; save every raw response byte-for-byte."""
    out, files = {}, []
    ids = sorted(set(ids))
    for i in range(0, len(ids), 50):
        batch = ids[i:i + 50]
        params = {"action": "wbgetentities", "ids": "|".join(batch), "props": props, "languages": "en", "format": "json"}
        r = requests.get("https://www.wikidata.org/w/api.php", params=params, headers=HEADERS, timeout=120)
        r.raise_for_status()
        name = f"{stem}_{i // 50:02d}.json"
        (folder / name).write_bytes(r.content)
        files.append({"file": name, "url": r.url, "sha256": sha256_bytes(r.content)})
        out.update(json.loads(r.content).get("entities", {}))
        time.sleep(1)
    return out, files


def main():
    now = dt.datetime.now(dt.timezone.utc)
    day = now.strftime("%Y-%m-%d")
    health_dir = fresh_dir(PROJECT / "data" / "raw" / "osm" / day / "health")
    sett_dir = fresh_dir(PROJECT / "data" / "raw" / "osm" / day / "settlement_context")
    wd_dir = fresh_dir(PROJECT / "data" / "raw" / "wikidata" / day)

    save_overpass(health_dir, HEALTH_QUERY, "Healthcare facilities, ambulance stations, hospital/clinic buildings, excluded categories")
    sett = save_overpass(sett_dir, SETTLEMENT_QUERY, "Context: named residential/place polygons, place nodes, admin_level=8 boundaries (settlement candidates)")

    # Wikidata P31 for every wikidata ID found on the context candidates (used to CONFIRM settlements, never to guess)
    qids = [e["tags"]["wikidata"] for e in sett["elements"] if e.get("tags", {}).get("wikidata", "").startswith("Q")]
    print(f"Wikidata: {len(set(qids))} entity IDs from context candidates")
    ents, f1 = wikidata_entities(qids, "claims|labels", wd_dir, "entities")
    p31 = {c["mainsnak"]["datavalue"]["value"]["id"]
           for e in ents.values() for c in e.get("claims", {}).get("P31", []) if c["mainsnak"].get("datavalue")}
    _, f2 = wikidata_entities(list(p31), "labels", wd_dir, "p31_labels")
    manifest = {
        "purpose": "Wikidata 'instance of' (P31) for wikidata IDs tagged on OSM settlement-context candidates",
        "api": "https://www.wikidata.org/w/api.php (wbgetentities)",
        "request_time_utc": now.isoformat(timespec="seconds"),
        "download_date": day,
        "n_entities_requested": len(set(qids)),
        "n_p31_classes": len(p31),
        "files": f1 + f2,
        "licence": WD_LICENCE,
    }
    (wd_dir / "download_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    print("  saved", len(f1) + len(f2), "Wikidata response files")


if __name__ == "__main__":
    main()
