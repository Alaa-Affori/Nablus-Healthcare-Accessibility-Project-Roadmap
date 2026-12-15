"""
Download named OSM places (landmarks, squares/roundabouts, universities, schools, mosques, neighbourhoods...) for the
location-resolution index. Same bbox as the 2026-12-13 road download. Writes data/raw/osm/2026-12-15/places/ (new folder;
earlier raw folders are not touched). Refuses to overwrite an existing successful download.
"""
import hashlib
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

import requests

ROOT = Path(__file__).resolve().parents[1]
D = ROOT / "data/raw/osm/2026-12-15/places"
Q = (D / "query.overpassql").read_text(encoding="utf-8")
SERVERS = ["https://overpass-api.de/api/interpreter", "https://overpass.kumi.systems/api/interpreter",
           "https://overpass.private.coffee/api/interpreter"]
if (D / "download_manifest.json").exists():
    sys.exit("download_manifest.json exists - refusing to overwrite the raw download")
errors, wait = [], 15
for attempt in range(8):
    url = SERVERS[attempt % len(SERVERS)]
    t = datetime.now(timezone.utc)
    try:
        r = requests.post(url, data={"data": Q}, headers={"User-Agent": "nablus-gis-student-project/1.0"}, timeout=300)
        ok = r.status_code == 200 and r.content.lstrip().startswith(b"{")
        if ok:
            js = r.json()
            ok = "elements" in js and not js.get("remark", "").lower().startswith(("runtime error", "error"))
    except Exception as e:
        r, ok = None, False
        errors.append({"server": url, "time_utc": t.isoformat(timespec="seconds"), "error": f"{type(e).__name__}: {e}"[:200]})
    if ok:
        (D / "response_raw.json").write_bytes(r.content)
        cnt = {}
        for el in js["elements"]:
            cnt[el["type"]] = cnt.get(el["type"], 0) + 1
        man = {"purpose": "Named OSM places for offline location resolution (landmarks, squares, roundabouts, universities, "
                          "schools, places of worship, neighbourhoods, parks...)",
               "server": url, "request_time_utc": t.isoformat(timespec="seconds"), "download_date": t.date().isoformat(),
               "http_status": r.status_code, "content_type": r.headers.get("content-type"),
               "bbox_S_W_N_E": "32.136,35.153,32.301,35.370", "extent_definition": "same bbox as data/raw/osm/2026-12-13/roads",
               "osm_snapshot_timestamp": js.get("osm3s", {}).get("timestamp_osm_base"), "generator": js.get("generator"),
               "element_counts": cnt, "response_bytes": len(r.content),
               "sha256": {"response_raw.json": hashlib.sha256(r.content).hexdigest(),
                          "query.overpassql": hashlib.sha256(Q.encode("utf-8")).hexdigest()},
               "overpass_errors_before_success": errors, "license": "ODbL 1.0 (c) OpenStreetMap contributors"}
        (D / "download_manifest.json").write_text(json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")
        print("ok", url, cnt)
        break
    if r is not None:
        errors.append({"server": url, "time_utc": t.isoformat(timespec="seconds"), "http_status": r.status_code,
                       "body_start": r.text[:120]})
    print("retry", attempt, url, errors[-1].get("http_status"), "wait", wait, flush=True)
    time.sleep(wait)
    wait = min(wait * 2, 120)
else:
    (D / "response_raw.json").unlink(missing_ok=True)
    sys.exit(f"all attempts failed: {errors}")
