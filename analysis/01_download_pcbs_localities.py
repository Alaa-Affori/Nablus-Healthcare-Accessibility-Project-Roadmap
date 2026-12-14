"""
Step 3a - Download the selected PCBS locality polygons (raw, unmodified).

Source : PCBS "Localities Palestine" ArcGIS feature service (layer 36)
Output : data/raw/pcbs/<YYYY-MM-DD>/
           localities_selected_native_3857.esrijson  (exactly as stored: Web Mercator, EPSG:3857)
           localities_selected_wgs84.geojson         (same features, reprojected by the server to EPSG:4326)
           layer_metadata.json, item_metadata.json   (service / item descriptions)
           download_manifest.json                    (URLs, query, time, record counts, SHA-256 checksums)

Raw files are never overwritten: if the dated folder already contains them, the script stops.

Run with QGIS's Python, e.g.:
  C:\\Users\\hp\\AppData\\Local\\Programs\\OSGeo4W\\bin\\python-qgis-ltr.bat analysis\\01_download_pcbs_localities.py
"""
import datetime as dt
import hashlib
import json
import sys
from pathlib import Path

import requests

PROJECT = Path(__file__).resolve().parents[1]
ITEM_ID = "409614954a094c43ab5074ffa37bee3d"
SERVICE = "https://services8.arcgis.com/x3OYmfTujNHGdoex/arcgis/rest/services/Localities_Palestine/FeatureServer"
LAYER = f"{SERVICE}/36"
ITEM_URL = f"https://www.arcgis.com/sharing/rest/content/items/{ITEM_ID}"

SELECTED = {
    "11150920": "Nablus",
    "11150960": "Balata Camp",
    "11150930": "Askar Camp (al Qadeem / Old)",
    "11150931": "Askar Camp (al Jadeed / New)",
    "11150875": "Beit Wazan",
    "11150835": "Zawata",
    "11150880": "Ein Beit el Ma Camp",
}
HEADERS = {"User-Agent": "gis-student-research-script/0.1"}


def get_json(url, params=None):
    r = requests.get(url, params=params, headers=HEADERS, timeout=120)
    r.raise_for_status()
    d = r.json()
    if isinstance(d, dict) and "error" in d:
        raise RuntimeError(f"Service error from {url}: {d['error']}")
    return r.url, d


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    access = dt.datetime.now(dt.timezone.utc)
    out = PROJECT / "data" / "raw" / "pcbs" / access.strftime("%Y-%m-%d")
    out.mkdir(parents=True, exist_ok=True)
    targets = ["localities_selected_native_3857.esrijson", "localities_selected_wgs84.geojson",
               "layer_metadata.json", "item_metadata.json", "download_manifest.json"]
    existing = [t for t in targets if (out / t).exists()]
    if existing:
        sys.exit(f"STOP: raw files already exist in {out}: {existing}. Raw data is never overwritten.")

    where = "LOCCODE IN (" + ",".join(f"'{c}'" for c in SELECTED) + ")"
    base = {"where": where, "outFields": "*", "returnGeometry": "true", "orderByFields": "LOCCODE"}

    url_native, native = get_json(f"{LAYER}/query", {**base, "outSR": "102100", "f": "json"})
    url_geojson, gj = get_json(f"{LAYER}/query", {**base, "outSR": "4326", "f": "geojson"})
    _, layer_meta = get_json(LAYER, {"f": "json"})
    _, item_meta = get_json(ITEM_URL, {"f": "json"})

    # --- checks before anything is written -------------------------------
    codes_native = [f["attributes"]["LOCCODE"] for f in native["features"]]
    codes_gj = [f["properties"]["LOCCODE"] for f in gj["features"]]
    if native.get("exceededTransferLimit") or gj.get("exceededTransferLimit"):
        sys.exit("STOP: server reported exceededTransferLimit - result incomplete.")
    if sorted(codes_native) != sorted(SELECTED) or sorted(codes_gj) != sorted(SELECTED):
        sys.exit(f"STOP: returned codes differ from selection. native={codes_native} geojson={codes_gj}")
    for f in native["features"]:
        if not f.get("geometry") or not f["geometry"].get("rings"):
            sys.exit(f"STOP: feature {f['attributes']['LOCCODE']} has no polygon geometry.")

    files = {
        "localities_selected_native_3857.esrijson": native,
        "localities_selected_wgs84.geojson": gj,
        "layer_metadata.json": layer_meta,
        "item_metadata.json": item_meta,
    }
    for name, data in files.items():
        (out / name).write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")

    manifest = {
        "source": "Palestinian Central Bureau of Statistics (PCBS) - 'تجمعات فلسطين _ Localities Palestine' ArcGIS feature service",
        "arcgis_item_id": ITEM_ID,
        "item_owner": item_meta.get("owner"),
        "item_modified_utc": dt.datetime.fromtimestamp(item_meta["modified"] / 1000, dt.timezone.utc).isoformat()
        if item_meta.get("modified") else None,
        "layer_url": LAYER,
        "license_info": item_meta.get("licenseInfo") or "NONE STATED",
        "access_datetime_utc": access.isoformat(timespec="seconds"),
        "where_clause": where,
        "selected_loccodes": SELECTED,
        "requests": {"native_3857_esrijson": url_native, "wgs84_geojson": url_geojson},
        "native_spatial_reference": native.get("spatialReference"),
        "feature_count": {"native": len(native["features"]), "geojson": len(gj["features"])},
        "sha256": {name: sha256(out / name) for name in files},
    }
    (out / "download_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")

    print(f"Saved to {out}")
    for f in native["features"]:
        a = f["attributes"]
        print(f"  {a['LOCCODE']}  OBJECTID={a['OBJECTID']:>4}  rings={len(f['geometry']['rings'])}  "
              f"vertices={sum(len(r) for r in f['geometry']['rings'])}  {a['NAMEEN']} / {a['NAMEAR']}")


if __name__ == "__main__":
    main()
