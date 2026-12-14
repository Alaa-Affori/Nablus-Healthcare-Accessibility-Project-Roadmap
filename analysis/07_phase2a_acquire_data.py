"""
Phase 2, Step 2A - data ACQUISITION only (no allocation, slope, snapping or accessibility).

Downloads into NEW raw folders (never overwrites; refuses if a target folder already has files):
  data/raw/dem/fabdem_v1-2/<day>/            FABDEM V1-2 tile N32E035 (byte-range extraction of one member of the official
                                            10x10 deg zip; CRC-32 verified against the archive's central directory) + readme
  data/raw/dem/copernicus_glo30/<day>/       Copernicus DEM GLO-30 COG tile N32 E035 (AWS open data, unmodified)
  data/raw/population/pcbs/<day>/            PCBS projected mid-year population, Nablus governorate by locality (xlsx + page)
  data/raw/population/worldpop_r2025a/<day>/ WorldPop Global2 R2025A v1, PSE constrained 100 m, 2017/2020/2025/2026
  data/raw/population/ghs_pop_r2023a/<day>/  GHS-POP R2023A 3 arcsec WGS84 tile R6_C22, epochs 2020 and 2025 (+ copyright)
  data/raw/population/meta_hrsl/<day>/       Meta/CIESIN HRSL general v1.5.3 COG tile lat_30_lon_30
  data/raw/osm/<day>/health_full_extent/     Overpass: same healthcare query as Step 4, bbox = full network extent + pad
Then writes a READ-ONLY facility reconciliation (original Step 4 snapshot vs the new full-extent snapshot) to
data/processed/qa/step2a_* and an inspection-only GeoPackage data/processed/phase2/phase2a_inspection.gpkg.

Phase 1 files, the main GeoPackage and all existing raw folders are never written.
Run: .venv\\Scripts\\python.exe analysis\\07_phase2a_acquire_data.py
"""
import datetime as dt
import hashlib
import io
import json
import sys
import time
import zipfile
from collections import Counter
from pathlib import Path

import geopandas as gpd
import pandas as pd
import requests
import shapely
from pyproj.transformer import TransformerGroup

PROJECT = Path(__file__).resolve().parents[1]
UA = {"User-Agent": "gis-student-research-script/0.1", "Accept-Encoding": "identity"}   # store exact server bytes
DAY = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
RAW = PROJECT / "data/raw"
GPKG = PROJECT / "data/processed/nablus_health.gpkg"
QA = PROJECT / "data/processed/qa"
INSPECT = PROJECT / "data/processed/phase2/phase2a_inspection.gpkg"
FREEZE = QA / "phase1_baseline_freeze.json"

FABDEM_ZIP = "https://data.bris.ac.uk/datasets/s5hqmjcdj8yo2ibzi9b4ew3sn/N30E030-N40E040_FABDEM_V1-2.zip"
FABDEM_MEMBER = "N32E035_FABDEM_V1-2.tif"
FABDEM_DOCS = ["https://data.bris.ac.uk/datasets/s5hqmjcdj8yo2ibzi9b4ew3sn/readme.txt",
               "https://data.bris.ac.uk/datasets/s5hqmjcdj8yo2ibzi9b4ew3sn/FABDEM-V1-2%20Changelog.pdf"]
COP_TILE = ("https://copernicus-dem-30m.s3.amazonaws.com/Copernicus_DSM_COG_10_N32_00_E035_00_DEM/"
            "Copernicus_DSM_COG_10_N32_00_E035_00_DEM.tif")
PCBS = ["https://www.pcbs.gov.ps/Portals/_Rainbow/Documents/Nablus.xlsx",
        "https://www.pcbs.gov.ps/Portals/_Rainbow/Documents/NablusE.html"]
WORLDPOP = [f"https://data.worldpop.org/GIS/Population/Global_2015_2030/R2025A/{y}/PSE/v1/100m/constrained/"
            f"pse_pop_{y}_CN_100m_R2025A_v1.tif" for y in (2017, 2020, 2025, 2026)]
WORLDPOP_DOC = "https://data.worldpop.org/repo/prj/Global_2015_2030/R2025A/doc/Global2_Release_Statement_R2025A_v1.pdf"
GHS = [f"https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_POP_GLOBE_R2023A/GHS_POP_E{y}_GLOBE_R2023A_4326_3ss/"
       f"V1-0/tiles/GHS_POP_E{y}_GLOBE_R2023A_4326_3ss_V1_0_R6_C22.zip" for y in (2020, 2025)]
GHS_DOC = "https://jeodpp.jrc.ec.europa.eu/ftp/jrc-opendata/GHSL/GHS_POP_GLOBE_R2023A/GHS_POP_E2020_GLOBE_R2023A_4326_3ss/copyright.txt"
HRSL = "https://dataforgood-fb-data.s3.amazonaws.com/hrsl-cogs/hrsl_general/v1.5/cog_globallat_30_lon_30_general-v1.5.3.tif"
OVERPASS = "https://overpass-api.de/api/interpreter"

LIC = {
    "fabdem": "CC BY-NC-SA 4.0 (non-commercial, share-alike). Required statement: FABDEM is produced using Copernicus "
              "WorldDEM-30 (c) DLR e.V. 2010-2014 and (c) Airbus Defence and Space GmbH 2014-2018 provided under COPERNICUS "
              "by the European Union and ESA; all rights reserved.",
    "copernicus": "Copernicus DEM GLO-30 Public: free licence (COPDEM-30 licence). (c) DLR e.V. 2010-2014 and (c) Airbus "
                  "Defence and Space GmbH 2014-2018 provided under COPERNICUS by the European Union and ESA; all rights reserved.",
    "pcbs": "No licence stated on the PCBS page; used for academic, non-commercial analysis with attribution to PCBS.",
    "worldpop": "CC BY 4.0. WorldPop, University of Southampton. Global2 R2025A v1 (alpha release; may change). DOI 10.5258/SOTON/WP00839.",
    "ghs": "CC BY 4.0, (c) European Union 1995-2026. Schiavina M., Freire S., Carioli A., MacManus K. (2023) GHS-POP R2023A, "
           "doi:10.2905/2FF68A52-5B5B-4A22-8F40-C41DA8332CFE.",
    "hrsl": "CC BY 4.0. Facebook Connectivity Lab and CIESIN - Columbia University. High Resolution Settlement Layer (HRSL).",
    "osm": "OpenStreetMap data (c) OpenStreetMap contributors, ODbL 1.0 - https://www.openstreetmap.org/copyright",
}


def sha(b):
    return hashlib.sha256(b).hexdigest()


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


CREATED = []          # folders/files created by THIS run - removed again if the run fails


def fresh_dir(p):
    if p.exists():
        sys.exit(f"STOP: {p} already exists - raw data is never overwritten")
    top = p
    while not top.parent.exists():
        top = top.parent
    p.mkdir(parents=True)
    CREATED.append(top)
    return p


class _CurlResponse:
    def __init__(self, content, headers):
        self.content, self.headers, self.status_code = content, headers, 200


def get_curl(url):
    """Windows curl (Schannel) - certificate IS verified by the Windows trust store, which completes the incomplete
    chain served by www.pcbs.gov.ps (Python's certifi verification rejects it). Verification is never disabled."""
    import subprocess
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        body, hdr = Path(td) / "b", Path(td) / "h"
        r = subprocess.run(["C:/Windows/System32/curl.exe", "--fail", "-sS", "-L", "-A", UA["User-Agent"],
                            "-H", "Accept-Encoding: identity", "-D", str(hdr), "-o", str(body), url],
                           capture_output=True, text=True, timeout=600)
        if r.returncode != 0:
            raise RuntimeError(f"curl {url}: {r.stderr.strip()}")
        headers = {}
        for line in hdr.read_text(errors="replace").splitlines():
            if ":" in line:
                k, v = line.split(":", 1)
                headers[k.strip().title()] = v.strip()
        return _CurlResponse(body.read_bytes(), headers)


def get(url, tries=4, **kw):
    if "pcbs.gov.ps" in url:
        return get_curl(url)
    last = None
    for i in range(tries):
        try:
            r = requests.get(url, headers=UA, timeout=600, **kw)
            if r.status_code == 200:
                return r
            last = f"HTTP {r.status_code}"
        except requests.RequestException as e:
            last = f"{type(e).__name__}: {e}"
        log("   retry", url.split("/")[-1], last)
        time.sleep(15 * (i + 1))
    raise RuntimeError(f"{url}: {last}")


def save(folder, name, r, url):
    b = r.content
    expected = r.headers.get("Content-Length")
    if expected is not None and int(expected) != len(b):
        raise RuntimeError(f"{name}: truncated ({len(b)} of {expected} bytes)")
    (folder / name).write_bytes(b)
    return {"file": name, "url": url, "bytes": len(b), "sha256": sha(b), "http_last_modified": r.headers.get("Last-Modified"),
            "http_etag": r.headers.get("ETag"), "retrieved_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}


def manifest(folder, meta, files):
    m = {**meta, "download_date": DAY, "files": files, "sha256": {f["file"]: f["sha256"] for f in files},
         "script": "analysis/07_phase2a_acquire_data.py"}
    (folder / "download_manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    return m


class HTTPRangeFile(io.RawIOBase):
    """Seekable read-only view of a remote file using HTTP Range requests (used to read ONE member of a large zip)."""

    def __init__(self, url, chunk=8 << 20):
        h = requests.head(url, headers=UA, timeout=120, allow_redirects=True)
        if h.headers.get("Accept-Ranges") != "bytes":
            raise RuntimeError("server does not support byte ranges")
        self.url, self.size, self.pos, self.chunk = url, int(h.headers["Content-Length"]), 0, chunk
        self.etag, self.last_modified = h.headers.get("ETag"), h.headers.get("Last-Modified")
        self.cache = {}
        self.requests = 0

    def seekable(self):
        return True

    def readable(self):
        return True

    def tell(self):
        return self.pos

    def seek(self, off, whence=0):
        self.pos = off if whence == 0 else (self.pos + off if whence == 1 else self.size + off)
        return self.pos

    def _block(self, i):
        if i not in self.cache:
            a, b = i * self.chunk, min(self.size, (i + 1) * self.chunk) - 1
            for k in range(5):
                try:
                    r = requests.get(self.url, headers={**UA, "Range": f"bytes={a}-{b}"}, timeout=600)
                    if r.status_code == 206 and len(r.content) == b - a + 1:
                        break
                except requests.RequestException:
                    pass
                time.sleep(10 * (k + 1))
            else:
                raise RuntimeError(f"range {a}-{b} failed")
            self.requests += 1
            if len(self.cache) > 4:
                self.cache.pop(next(iter(self.cache)))
            self.cache[i] = r.content
        return self.cache[i]

    def read(self, n=-1):
        if n is None or n < 0:
            n = self.size - self.pos
        out = bytearray()
        while n > 0 and self.pos < self.size:
            i, o = divmod(self.pos, self.chunk)
            blk = self._block(i)[o:o + n]
            out += blk
            self.pos += len(blk)
            n -= len(blk)
        return bytes(out)

    def readinto(self, b):
        d = self.read(len(b))
        b[:len(d)] = d
        return len(d)


# =====================================================================================================
def acquire_fabdem():
    folder = fresh_dir(RAW / "dem/fabdem_v1-2" / DAY)
    log("FABDEM: reading central directory of", FABDEM_ZIP.split("/")[-1])
    f = HTTPRangeFile(FABDEM_ZIP)
    z = zipfile.ZipFile(f)
    info = z.getinfo(FABDEM_MEMBER)
    data = z.read(FABDEM_MEMBER)               # zipfile verifies the CRC-32 stored in the archive (BadZipFile if not)
    if len(data) != info.file_size or (zipfile.crc32(data) & 0xFFFFFFFF) != info.CRC:
        raise RuntimeError("FABDEM member size/CRC mismatch")
    (folder / FABDEM_MEMBER).write_bytes(data)
    listing = [{"member": i.filename, "file_size": i.file_size, "compress_size": i.compress_size, "crc32": f"{i.CRC:08x}",
                "date_time": list(i.date_time)} for i in z.infolist()]
    (folder / "archive_member_listing.json").write_text(json.dumps(listing, indent=1), encoding="utf-8")
    files = [{"file": FABDEM_MEMBER, "url": f"{FABDEM_ZIP} :: {FABDEM_MEMBER}", "bytes": len(data), "sha256": sha(data),
              "crc32_verified_against_archive": f"{info.CRC:08x}",
              "retrieved_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}]
    lb = (folder / "archive_member_listing.json").read_bytes()
    files.append({"file": "archive_member_listing.json", "url": "generated from the archive's central directory",
                  "bytes": len(lb), "sha256": sha(lb)})
    for u in FABDEM_DOCS:
        name = u.split("/")[-1].replace("%20", "_")
        files.append(save(folder, name, get(u), u))
    m = manifest(folder, {"dataset": "FABDEM V1-2 (Forest And Buildings removed Copernicus DEM)", "version": "V1-2 (Jan 2023)",
                          "doi": "10.5523/bris.s5hqmjcdj8yo2ibzi9b4ew3sn", "citation": "Hawker et al. (2022) Environ. Res. Lett. 17 024016",
                          "tile": "N32E035 (32-33N, 35-36E), 1 arc-second", "vertical_datum": "EGM2008 (as Copernicus GLO-30)",
                          "acquisition_method": "Only the needed 1x1 degree member was read from the official 10x10 degree zip with HTTP "
                                                "byte-range requests (disk space); its bytes are identical to the archive member "
                                                "(CRC-32 checked against the archive's own central directory).",
                          "source_archive": {"url": FABDEM_ZIP, "bytes": f.size, "etag": f.etag, "last_modified": f.last_modified,
                                             "range_requests": f.requests},
                          "licence": LIC["fabdem"]}, files)
    log("   FABDEM tile", len(data), "bytes, sha", m["sha256"][FABDEM_MEMBER][:16])
    return m


def acquire_simple(sub, urls, meta, docs=()):
    folder = fresh_dir(RAW / sub / DAY)
    files = []
    for u in list(urls) + list(docs):
        log(" ", sub, "<-", u.split("/")[-1])
        files.append(save(folder, u.split("/")[-1], get(u), u))
    return manifest(folder, meta, files)


def acquire_osm_health(ext_wgs):
    folder = fresh_dir(RAW / "osm" / DAY / "health_full_extent")
    old_q = (RAW / "osm/2026-12-13/health/query.overpassql").read_bytes().decode("utf-8")
    old_bbox = "32.143,35.161,32.294,35.361"
    W, S, E, N = ext_wgs.bounds
    bbox = f"{S - 0.003:.3f},{W - 0.003:.3f},{N + 0.003:.3f},{E + 0.003:.3f}"
    if old_bbox not in old_q:
        sys.exit("STOP: original health query bbox not found - cannot reuse the identical query text")
    query = old_q.replace(old_bbox, bbox)               # identical query text, only the bbox changes
    for k in range(6):
        t0 = dt.datetime.now(dt.timezone.utc)
        try:
            r = requests.post(OVERPASS, data={"data": query}, headers=UA, timeout=400)
            if r.status_code == 200:
                d = json.loads(r.content)
                if not d.get("remark"):
                    break
        except (requests.RequestException, ValueError):
            pass
        log("   Overpass retry", k + 1)
        time.sleep([30, 60, 120, 240, 480, 600][k])
    else:
        raise RuntimeError("Overpass failed")
    (folder / "query.overpassql").write_bytes(query.encode("utf-8"))
    (folder / "response_raw.json").write_bytes(r.content)
    els = d["elements"]
    m = {"purpose": "Healthcare facilities etc. (IDENTICAL query to Step 4 health download) for the FULL network extent",
         "server": OVERPASS, "request_time_utc": t0.isoformat(timespec="seconds"), "download_date": t0.date().isoformat(),
         "http_status": r.status_code, "osm_snapshot_timestamp": d.get("osm3s", {}).get("timestamp_osm_base"),
         "generator": d.get("generator"), "bbox_S_W_N_E": bbox, "previous_bbox_S_W_N_E": old_bbox,
         "query_identical_to_step4_except_bbox": True,
         "element_counts_by_type": dict(Counter(e["type"] for e in els)), "element_count_total": len(els),
         "response_bytes": len(r.content),
         "sha256": {"response_raw.json": sha(r.content), "query.overpassql": sha(query.encode("utf-8"))},
         "licence": LIC["osm"], "attribution": "(c) OpenStreetMap contributors"}
    (folder / "download_manifest.json").write_text(json.dumps(m, ensure_ascii=False, indent=2), encoding="utf-8")
    log("   OSM snapshot", m["osm_snapshot_timestamp"], m["element_counts_by_type"])
    return m, d


# =====================================================================================================
def element_points(elements, tf):
    rows = []
    for e in elements:
        t = e.get("tags", {})
        if e["type"] == "node":
            pts = [(e["lon"], e["lat"])]
        elif e["type"] == "way":
            pts = [(g["lon"], g["lat"]) for g in e.get("geometry", []) if g]
        else:
            pts = [(g["lon"], g["lat"]) for mbr in e.get("members", []) for g in (mbr.get("geometry") or []) if g]
            if not pts and "lon" in e:
                pts = [(e["lon"], e["lat"])]
        if not pts:
            continue
        xs, ys = tf.transform([p[0] for p in pts], [p[1] for p in pts])
        geom = shapely.Point(xs[0], ys[0]) if len(pts) == 1 else shapely.MultiPoint(list(zip(xs, ys))).centroid
        cat = ("health" if (t.get("amenity") in ("hospital", "clinic", "doctors", "dentist", "pharmacy") or "healthcare" in t)
               else "ambulance" if t.get("emergency") == "ambulance_station"
               else "excluded_category" if t.get("amenity") in ("nursing_home", "social_facility")
               else "hc_building_context" if t.get("building") in ("hospital", "clinic") else "other")
        rows.append({"osm_type": e["type"], "osm_id": e["id"], "osm_version": e.get("version"), "osm_timestamp": e.get("timestamp"),
                     "category": cat, "amenity": t.get("amenity", ""), "healthcare": t.get("healthcare", ""),
                     "name": t.get("name", ""), "name_ar": t.get("name:ar", ""), "name_en": t.get("name:en", ""),
                     "tags_json": json.dumps(t, ensure_ascii=False, sort_keys=True),
                     "geom_note": "node" if e["type"] == "node" else "centroid of vertices (inspection only)", "geometry": geom})
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:28191")


def reconcile(old_raw, new_raw, new_snapshot, tf):
    sa = gpd.read_file(GPKG, layer="study_area").geometry.union_all()
    buf = gpd.read_file(GPKG, layer="study_area_buffer_3km").geometry.union_all()
    ext = gpd.read_file(GPKG, layer="network_extent").geometry.union_all()
    old = element_points(old_raw["elements"], tf)
    new = element_points(new_raw["elements"], tf)

    def zone(g):
        return ("study_area" if sa.contains(g) else "buffer_ring" if buf.contains(g)
                else "margin_1km" if ext.contains(g) else "outside_extent")
    for df in (old, new):
        df["zone"] = [zone(g) for g in df.geometry]
    key = lambda df: dict(zip(zip(df.osm_type, df.osm_id), df.index))
    ko, kn = key(old), key(new)
    rows = []
    for k in sorted(set(ko) | set(kn)):
        o = old.loc[ko[k]] if k in ko else None
        n = new.loc[kn[k]] if k in kn else None
        if o is not None and n is not None:
            status = "unchanged" if o.osm_version == n.osm_version else "modified_since_step4"
        elif n is not None:
            status = "new_in_step2a_snapshot" if n.zone in ("study_area", "buffer_ring") else "margin_only_new_coverage"
            if n.zone == "outside_extent":
                status = "outside_extent"
        else:
            status = "absent_in_step2a_snapshot (deleted, retagged or moved)"
        src = n if n is not None else o
        moved = (o is not None and n is not None and o.geometry.distance(n.geometry) > 0.01)
        rows.append({"osm_type": k[0], "osm_id": k[1], "category": src.category, "amenity": src.amenity,
                     "healthcare": src.healthcare, "name": src["name"], "zone_new": n.zone if n is not None else "",
                     "zone_step4": o.zone if o is not None else "", "version_step4": o.osm_version if o is not None else None,
                     "version_step2a": n.osm_version if n is not None else None, "moved_m": round(o.geometry.distance(n.geometry), 2) if moved else 0.0,
                     "reconciliation_status": status, "geometry": src.geometry})
    rec = gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:28191")
    margin = new[(new.zone == "margin_1km")].copy()
    margin["osm_snapshot"] = new_snapshot
    margin["note"] = ("Step 2A raw candidate in the 1 km routing margin - NOT processed with the Step 4 rules, NOT a facility "
                      "layer; inspection only")
    return rec, margin


def gpkg_layer_fingerprints():
    """Content fingerprints of every layer of the main GeoPackage (robust to SQLite WAL checkpoints by QGIS)."""
    import importlib.util
    import pyogrio
    spec = importlib.util.spec_from_file_location("b06", PROJECT / "analysis/06_build_walk_networks.py")
    b06 = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(b06)
    return {lyr: b06.fingerprint_df(pyogrio.read_dataframe(GPKG, layer=lyr)) for lyr in pyogrio.list_layers(GPKG)[:, 0]}


def main():
    t0 = time.time()
    if not FREEZE.exists():
        sys.exit("STOP: Phase 1 freeze record missing")
    freeze = json.loads(FREEZE.read_text(encoding="utf-8"))

    def frozen_ok():
        return all(hashlib.sha256((PROJECT / f).read_bytes()).hexdigest() == h for f, h in freeze["files_sha256"].items())
    if not frozen_ok():
        sys.exit("STOP: Phase 1 frozen files differ from the freeze record")
    gpkg_before = gpkg_layer_fingerprints()
    raw_before = {str(p): sha(p.read_bytes()) for p in RAW.rglob("*") if p.is_file()}
    if INSPECT.exists():
        sys.exit(f"STOP: {INSPECT} already exists")
    tf = [t for t in TransformerGroup("EPSG:4326", "EPSG:28191", always_xy=True).transformers
          if "Palestine 1923 to WGS 84 (1)" in t.description][0]
    tinv = [t for t in TransformerGroup("EPSG:28191", "EPSG:4326", always_xy=True).transformers
            if "Palestine 1923 to WGS 84 (1)" in t.description][0]
    ext = gpd.read_file(GPKG, layer="network_extent").geometry.union_all()
    ext_wgs = shapely.transform(ext.buffer(300), lambda x, y: tinv.transform(x, y), interleaved=False)
    W, S, E, N = ext_wgs.bounds
    if not (32 <= S and N < 33 and 35 <= W and E < 36):
        sys.exit("STOP: extent not inside the single 1x1 degree tile N32E035")

    results = {}
    log("DEM: FABDEM"); results["fabdem"] = acquire_fabdem()
    log("DEM: Copernicus GLO-30")
    results["copernicus"] = acquire_simple("dem/copernicus_glo30", [COP_TILE], {
        "dataset": "Copernicus DEM GLO-30 Public (DSM)", "tile": "N32 E035, 1 arc-second, COG",
        "source": "AWS Open Data bucket copernicus-dem-30m", "vertical_datum": "EGM2008", "licence": LIC["copernicus"],
        "note": "Digital SURFACE model (includes buildings/trees); FABDEM is derived from Copernicus 2021_1"})
    log("Population: PCBS")
    results["pcbs"] = acquire_simple("population/pcbs", PCBS, {
        "dataset": "PCBS - Projected Mid-Year Population for Nablus Governorate by Locality 2017-2021",
        "reference_years": "2017-2021 (projections based on the 2017 census)", "unit": "PCBS locality (LOCCODE)",
        "licence": LIC["pcbs"],
        "known_gap": "PCBS yearbooks list a newer 'by Locality 2017-2026' table; it could not be located on the redesigned "
                     "PCBS website on the download date and was NOT acquired."})
    log("Population: WorldPop")
    results["worldpop"] = acquire_simple("population/worldpop_r2025a", WORLDPOP, {
        "dataset": "WorldPop Global2 R2025A v1 - State of Palestine, constrained, 100 m (3 arc-sec) population counts",
        "reference_years": [2017, 2020, 2025, 2026], "licence": LIC["worldpop"]}, docs=[WORLDPOP_DOC])
    log("Population: GHS-POP")
    results["ghs"] = acquire_simple("population/ghs_pop_r2023a", GHS, {
        "dataset": "GHS-POP R2023A, WGS84 3 arc-second tiles, tile R6_C22 (approx. 29.1-39.1N, 30-40E)",
        "reference_years": [2020, 2025], "licence": LIC["ghs"]}, docs=[GHS_DOC])
    log("Population: Meta HRSL")
    results["hrsl"] = acquire_simple("population/meta_hrsl", [HRSL], {
        "dataset": "High Resolution Settlement Layer (HRSL) general population, v1.5.3 COG tile lat_30_lon_30 (30-40N, 30-40E)",
        "resolution": "1 arc-second", "reference_year": "not stated in the file name; to be checked in Step 2B",
        "note": "No Palestine-specific HRSL dataset was found on HDX; the global AWS tile was used.", "licence": LIC["hrsl"]})
    log("OSM: healthcare, full extent")
    m_osm, new_raw = acquire_osm_health(ext_wgs)
    results["osm_health_full_extent"] = m_osm

    old_raw = json.loads((RAW / "osm/2026-12-13/health/response_raw.json").read_bytes())
    old_snap = json.loads((RAW / "osm/2026-12-13/health/download_manifest.json").read_text(encoding="utf-8"))["osm_snapshot_timestamp"]
    rec, margin = reconcile(old_raw, new_raw, m_osm["osm_snapshot_timestamp"], tf)
    if not INSPECT.parent.exists():
        INSPECT.parent.mkdir(parents=True)
        CREATED.append(INSPECT.parent)
    CREATED.append(INSPECT)
    margin.to_file(INSPECT, layer="osm_health_margin_candidates", driver="GPKG", engine="pyogrio")
    rec.to_file(INSPECT, layer="osm_health_snapshot_reconciliation", driver="GPKG", engine="pyogrio")
    gpd.GeoDataFrame([{"name": "network extent + 300 m DEM padding (WGS84 bounds)", "geometry": ext.buffer(300)}],
                     geometry="geometry", crs="EPSG:28191").to_file(INSPECT, layer="acquisition_extent", driver="GPKG", engine="pyogrio")
    for q in ("step2a_facility_reconciliation.csv", "step2a_acquisition_report.json"):
        if (QA / q).exists():
            sys.exit(f"STOP: {q} exists")
        CREATED.append(QA / q)
    rec.drop(columns="geometry").to_csv(QA / "step2a_facility_reconciliation.csv", index=False, encoding="utf-8-sig")
    hc = rec[rec.category == "health"]
    summary = {"step4_snapshot": old_snap, "step2a_snapshot": m_osm["osm_snapshot_timestamp"],
               "status_counts_all_categories": rec.reconciliation_status.value_counts().to_dict(),
               "health_status_by_zone": hc.groupby(["reconciliation_status", "zone_new"]).size().rename("n").reset_index().to_dict("records"),
               "margin_candidates_by_category": margin.category.value_counts().to_dict(),
               "margin_health_by_amenity_or_healthcare": margin[margin.category == "health"].apply(
                   lambda r: r.amenity or f"healthcare={r.healthcare}", axis=1).value_counts().to_dict() if len(margin) else {}}
    downloads = {k: {"files": v.get("files", [{"file": f, "sha256": h} for f, h in v.get("sha256", {}).items()]),
                     **{x: v.get(x) for x in ("dataset", "licence", "osm_snapshot_timestamp")}} for k, v in results.items()}
    # protection checks
    raw_after = {str(p): sha(p.read_bytes()) for p in RAW.rglob("*") if p.is_file() and str(p) in raw_before}
    report = {"step": "Phase 2 / 2A data acquisition", "day": DAY, "downloads": downloads, "facility_reconciliation": summary,
              "protection": {"phase1_frozen_files_unchanged": frozen_ok(), "existing_raw_files_unchanged": raw_after == raw_before,
                             "main_gpkg_all_18_layers_content_unchanged": gpkg_before == gpkg_layer_fingerprints()},
              "runtime_s": round(time.time() - t0, 1)}
    (QA / "step2a_acquisition_report.json").write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({"protection": report["protection"], "reconciliation": summary}, indent=1, ensure_ascii=False, default=str))
    if not all(report["protection"].values()):
        sys.exit("WARNING: a protection check failed - see report")
    log("done in", round(time.time() - t0), "s")


if __name__ == "__main__":
    try:
        main()
    except BaseException as exc:
        import shutil
        for c in reversed(CREATED):
            if c.is_dir():
                shutil.rmtree(c, ignore_errors=True)
            elif c.exists():
                c.unlink()
        print("FAILED - removed everything this run created:", [str(c) for c in CREATED], "|", repr(exc))
        raise
