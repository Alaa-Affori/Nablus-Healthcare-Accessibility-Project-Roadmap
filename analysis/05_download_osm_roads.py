"""
Step 5a - Download RAW OSM road data (no filtering, no processing).

Extent: bbox of the approved study_area_buffer_3km + 1 km routing margin, padded by 0.003 deg
        (S,W,N,E = 32.136,35.153,32.301,35.370). The approved polygons are only READ to document
        the extent; nothing is written to the GeoPackage.

Outputs (never overwritten; byte-for-byte):
  data/raw/osm/<date>/roads/         query.overpassql, highways_raw.osm (XML), download_manifest.json
  data/raw/osm/<date>/road_context/  query.overpassql, response_raw.json,    download_manifest.json

Run with the project environment:
  .venv\\Scripts\\python.exe analysis\\05_download_osm_roads.py
"""
import datetime as dt
import hashlib
import json
import re
import sys
import time
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import osmnx
import pyproj
import requests

PROJECT = Path(__file__).resolve().parents[1]
HEADERS = {"User-Agent": "gis-student-research-script/0.1"}
# 2026-12-13: the mirrors overpass.private.coffee and overpass.kumi.systems returned
# "runtime error: open64: ... osm3s_osm_base" (database unavailable) -> only the main server is used,
# with exponential backoff as requested by its "at capacity" message.
SERVERS = ["https://overpass-api.de/api/interpreter"]
BACKOFF_S = [30, 60, 120, 240, 480, 600, 600]
BBOX = "32.136,35.153,32.301,35.370"   # S,W,N,E  (buffer + 1 km margin, padded 0.003 deg)

ROAD_QUERY = f"""[out:xml][timeout:300][maxsize:268435456][bbox:{BBOX}];
way["highway"];
(._; >;);
out meta;
"""

CONTEXT_QUERY = f"""[out:json][timeout:300][bbox:{BBOX}];
(
  node["barrier"];
  nwr["military"="checkpoint"];
  nwr["barrier"="checkpoint"];
  nwr["checkpoint"];
);
out meta geom;
"""

LICENCE = ("OpenStreetMap data (c) OpenStreetMap contributors, available under the Open Database Licence "
           "(ODbL) 1.0 - https://www.openstreetmap.org/copyright")


def sha(b):
    return hashlib.sha256(b).hexdigest()


def fresh_dir(p):
    if p.exists() and any(p.iterdir()):
        sys.exit(f"STOP: {p} already contains files - raw data is never overwritten.")
    p.mkdir(parents=True, exist_ok=True)
    return p


def post(query, kind):
    """kind: 'xml' or 'json'. Returns (server, request_time, response, warnings)."""
    errors = []
    for attempt in range(len(BACKOFF_S) + 1):
        if attempt:
            print(f"  waiting {BACKOFF_S[attempt - 1]} s before attempt {attempt + 1}", flush=True)
            time.sleep(BACKOFF_S[attempt - 1])
        for url in SERVERS:
            t0 = dt.datetime.now(dt.timezone.utc)
            try:
                r = requests.post(url, data={"data": query}, headers=HEADERS, timeout=1000)
            except Exception as e:  # noqa: BLE001
                errors.append(f"{t0.isoformat(timespec='seconds')} {url}: {type(e).__name__}: {e}")
                print("  retry:", errors[-1], flush=True); continue
            if r.status_code != 200:
                errors.append(f"{t0.isoformat(timespec='seconds')} {url}: HTTP {r.status_code}")
                print("  retry:", errors[-1], flush=True); continue
            body = r.content
            if kind == "xml":
                head = body[:2000].decode("utf-8", "replace")
                if "<osm" not in head:
                    errors.append(f"{t0.isoformat(timespec='seconds')} {url}: response is not OSM XML: {body[:120]!r}"); print("  retry:", errors[-1], flush=True); continue
                remarks = re.findall(rb"<remark>(.*?)</remark>", body, flags=re.S)
                if remarks:
                    errors.append(f"{url}: remark {remarks[0][:200]!r}"); print("  retry:", errors[-1], flush=True); continue
            else:
                try:
                    d = json.loads(body)
                except Exception as e:  # noqa: BLE001
                    errors.append(f"{url}: invalid JSON {e}"); print("  retry:", errors[-1], flush=True); continue
                if d.get("remark"):
                    errors.append(f"{url}: remark {d['remark'][:200]}"); print("  retry:", errors[-1], flush=True); continue
            return url, t0, r, errors
    sys.exit("STOP: Overpass failed on all servers:\n" + "\n".join(errors))


def xml_summary(body):
    root = ET.fromstring(body)
    meta = root.find("meta")
    counts = Counter(el.tag for el in root if el.tag in ("node", "way", "relation"))
    node_ids = {el.get("id") for el in root.iter("node")}
    missing = sum(1 for w in root.iter("way") for nd in w.iter("nd") if nd.get("ref") not in node_ids)
    lats = [float(n.get("lat")) for n in root.iter("node")]
    lons = [float(n.get("lon")) for n in root.iter("node")]
    return {"osm_snapshot_timestamp": meta.get("osm_base") if meta is not None else None,
            "generator": root.get("generator"), "element_counts": dict(counts),
            "way_node_refs_missing_from_file": missing,
            "node_extent_S_W_N_E": [min(lats), min(lons), max(lats), max(lons)] if lats else None}


def main():
    now = dt.datetime.now(dt.timezone.utc)
    day = now.strftime("%Y-%m-%d")
    roads = fresh_dir(PROJECT / "data/raw/osm" / day / "roads")
    ctx = fresh_dir(PROJECT / "data/raw/osm" / day / "road_context")
    env = {"python_env": sys.executable, "osmnx": osmnx.__version__, "pyproj": pyproj.__version__,
           "proj": pyproj.proj_version_str, "requests": requests.__version__}

    # ---- roads (XML) --------------------------------------------------
    print("Overpass: highway ways + nodes (XML)")
    url, t0, r, errs = post(ROAD_QUERY, "xml")
    qbytes = ROAD_QUERY.encode("utf-8")
    (roads / "query.overpassql").write_bytes(qbytes)
    (roads / "highways_raw.osm").write_bytes(r.content)
    summ = xml_summary(r.content)
    man = {"purpose": "RAW OSM highway=* ways with all their nodes (no filtering)",
           "server": url, "request_time_utc": t0.isoformat(timespec="seconds"), "download_date": t0.date().isoformat(),
           "http_status": r.status_code, "content_type": r.headers.get("Content-Type"),
           "bbox_S_W_N_E": BBOX, "extent_definition": "bbox of study_area_buffer_3km + 1000 m (EPSG:28191), converted to WGS84 with 'Palestine 1923 to WGS 84 (1)', padded 0.003 deg",
           **summ, "response_bytes": len(r.content),
           "sha256": {"highways_raw.osm": sha(r.content), "query.overpassql": sha(qbytes)},
           "overpass_errors_before_success": errs, "environment": env, "licence": LICENCE,
           "attribution": "(c) OpenStreetMap contributors"}
    (roads / "download_manifest.json").write_bytes(json.dumps(man, ensure_ascii=False, indent=2).encode("utf-8"))
    print("  ", {k: man[k] for k in ("server", "osm_snapshot_timestamp", "element_counts", "response_bytes")})

    # ---- context (JSON) -----------------------------------------------
    print("Overpass: barriers / checkpoints (JSON)")
    url2, t1, r2, errs2 = post(CONTEXT_QUERY, "json")
    q2 = CONTEXT_QUERY.encode("utf-8")
    (ctx / "query.overpassql").write_bytes(q2)
    (ctx / "response_raw.json").write_bytes(r2.content)
    d2 = json.loads(r2.content)
    man2 = {"purpose": "CONTEXT ONLY: barrier nodes and checkpoint features (not used to alter network connectivity)",
            "server": url2, "request_time_utc": t1.isoformat(timespec="seconds"), "download_date": t1.date().isoformat(),
            "http_status": r2.status_code, "osm_snapshot_timestamp": d2.get("osm3s", {}).get("timestamp_osm_base"),
            "generator": d2.get("generator"), "bbox_S_W_N_E": BBOX,
            "element_counts": dict(Counter(e["type"] for e in d2["elements"])), "response_bytes": len(r2.content),
            "sha256": {"response_raw.json": sha(r2.content), "query.overpassql": sha(q2)},
            "overpass_errors_before_success": errs2, "environment": env, "licence": LICENCE,
            "attribution": "(c) OpenStreetMap contributors"}
    (ctx / "download_manifest.json").write_bytes(json.dumps(man2, ensure_ascii=False, indent=2).encode("utf-8"))
    print("  ", {k: man2[k] for k in ("server", "osm_snapshot_timestamp", "element_counts", "response_bytes")})

    # ---- verify what is on disk ---------------------------------------
    for folder, m in ((roads, man), (ctx, man2)):
        for f, h in m["sha256"].items():
            ok = sha((folder / f).read_bytes()) == h
            print(f"  verify {folder.name}/{f}: {'OK' if ok else 'MISMATCH'}")
            if not ok:
                sys.exit("STOP: checksum mismatch on disk")


if __name__ == "__main__":
    main()
