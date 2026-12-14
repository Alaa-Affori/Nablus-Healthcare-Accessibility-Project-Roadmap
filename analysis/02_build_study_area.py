"""
Step 3b - Validate the PCBS locality polygons and build the study area layers.

Input  : data/raw/pcbs/<date>/localities_selected_native_3857.esrijson   (read only)
Output : data/processed/nablus_health.gpkg  layers:
           localities             - 7 PCBS locality polygons, EPSG:28191
           study_area             - union (dissolve) of the localities, EPSG:28191
           study_area_buffer_3km  - study area grown outward by 3 000 m, EPSG:28191
         data/processed/qa/step3_geometry_qa.json  - full validation report

Rules followed:
  * Geometry problems are REPORTED, never silently repaired or removed.
    If any polygon is invalid the script stops before writing anything.
  * Reprojection 3857 -> 28191 uses only the EPSG "Palestine 1923 to WGS 84 (1)"
    datum transformation (~2 m accuracy); the "ballpark" fallback is refused.

Run with QGIS's Python:
  C:\\Users\\hp\\AppData\\Local\\Programs\\OSGeo4W\\bin\\python-qgis-ltr.bat analysis\\02_build_study_area.py <raw_date>
"""
import datetime as dt
import itertools
import json
import sys
from pathlib import Path

import geopandas as gpd
import shapely
from pyproj import Geod
from pyproj.transformer import TransformerGroup
from shapely.ops import transform as shp_transform

PROJECT = Path(__file__).resolve().parents[1]
RAW_DATE = sys.argv[1] if len(sys.argv) > 1 else "2026-12-13"
RAW = PROJECT / "data" / "raw" / "pcbs" / RAW_DATE / "localities_selected_native_3857.esrijson"
GPKG = PROJECT / "data" / "processed" / "nablus_health.gpkg"
QA_DIR = PROJECT / "data" / "processed" / "qa"
TARGET = "EPSG:28191"
BUFFER_M = 3000
NEAR_GAP_M = 5.0          # polygons closer than this but not touching are flagged as possible slivers
EXPECTED = {"11150920", "11150960", "11150930", "11150931", "11150875", "11150835", "11150880"}


def pick_transformer():
    tg = TransformerGroup("EPSG:3857", TARGET, always_xy=True)
    for t in tg.transformers:
        if "Palestine 1923 to WGS 84 (1)" in t.description and "Ballpark" not in t.description:
            return t
    sys.exit("STOP: required datum transformation 'Palestine 1923 to WGS 84 (1)' not available.")


def ring_info(geom):
    polys = list(geom.geoms) if geom.geom_type == "MultiPolygon" else [geom]
    return len(polys), sum(len(p.interiors) for p in polys)


def main():
    if not RAW.exists():
        sys.exit(f"STOP: raw file not found: {RAW}")
    raw = gpd.read_file(RAW, engine="pyogrio")
    qa = {"input": str(RAW.relative_to(PROJECT)), "input_crs": str(raw.crs), "run_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")}
    if raw.crs is None or raw.crs.to_epsg() != 3857:
        sys.exit(f"STOP: unexpected input CRS {raw.crs}")

    # ---------- 1. completeness + duplicates (on raw data) ------------------
    codes = list(raw["LOCCODE"])
    qa["feature_count"] = len(raw)
    qa["missing_codes"] = sorted(EXPECTED - set(codes))
    qa["unexpected_codes"] = sorted(set(codes) - EXPECTED)
    qa["duplicate_loccode"] = sorted({c for c in codes if codes.count(c) > 1})
    qa["duplicate_objectid"] = sorted({o for o in raw["OBJECTID"] if list(raw["OBJECTID"]).count(o) > 1})
    norm = [shapely.normalize(g).wkb for g in raw.geometry]
    qa["duplicate_geometries"] = [[codes[i], codes[j]] for i, j in itertools.combinations(range(len(raw)), 2) if norm[i] == norm[j]]

    # ---------- 2. validity (raw CRS, before any change) --------------------
    qa["validity_raw_3857"] = {c: shapely.is_valid_reason(g) for c, g in zip(codes, raw.geometry)}
    invalid = {c: r for c, r in qa["validity_raw_3857"].items() if r != "Valid Geometry"}

    # ---------- 3. reproject with the explicit datum transformation ---------
    tr = pick_transformer()
    qa["transformation"] = {"description": tr.description, "accuracy_m": tr.accuracy}
    loc = raw.copy()
    loc["geometry"] = [shp_transform(tr.transform, g) for g in raw.geometry]
    loc = loc.set_crs(TARGET, allow_override=True)
    qa["validity_28191"] = {c: shapely.is_valid_reason(g) for c, g in zip(codes, loc.geometry)}
    invalid.update({c: r for c, r in qa["validity_28191"].items() if r != "Valid Geometry"})

    qa["structure"] = {}
    for c, g in zip(codes, loc.geometry):
        parts, holes = ring_info(g)
        qa["structure"][c] = {"type": g.geom_type, "parts": parts, "holes": holes,
                              "vertices": int(shapely.get_num_coordinates(g)),
                              "hole_areas_m2": [round(shapely.Polygon(h).area, 1) for p in (g.geoms if g.geom_type == "MultiPolygon" else [g]) for h in p.interiors]}

    if invalid or qa["missing_codes"] or qa["duplicate_loccode"] or qa["duplicate_geometries"]:
        QA_DIR.mkdir(parents=True, exist_ok=True)
        (QA_DIR / "step3_geometry_qa.json").write_text(json.dumps(qa, ensure_ascii=False, indent=2), encoding="utf-8")
        print(json.dumps(qa, ensure_ascii=False, indent=2))
        sys.exit(f"STOP: problems found, nothing written to the GeoPackage. invalid={invalid}")

    # ---------- 4. overlaps / touching / near gaps (pairwise) --------------
    pairs = []
    for i, j in itertools.combinations(range(len(loc)), 2):
        a, b = loc.geometry.iloc[i], loc.geometry.iloc[j]
        inter = a.intersection(b)
        d = a.distance(b)
        rel = "disjoint"
        if inter.area > 0:
            rel = "OVERLAP"
        elif a.touches(b):
            rel = "touch (shared edge/point)"
        elif d < NEAR_GAP_M:
            rel = f"NEAR-GAP (<{NEAR_GAP_M} m apart, not touching)"
        if rel != "disjoint":
            pairs.append({"a": codes[i], "b": codes[j], "relation": rel,
                          "overlap_m2": round(inter.area, 2), "distance_m": round(d, 3)})
    qa["pairwise"] = pairs

    # ---------- 5. union -> study area; detect enclosed gaps ----------------
    union = shapely.union_all(list(loc.geometry))
    own_holes = shapely.union_all([shapely.Polygon(h) for g in loc.geometry
                                   for p in (g.geoms if g.geom_type == "MultiPolygon" else [g]) for h in p.interiors]) \
        if any(s["holes"] for s in qa["structure"].values()) else shapely.Polygon()
    u_parts, u_holes = ring_info(union)
    union_holes = [shapely.Polygon(h) for p in (union.geoms if union.geom_type == "MultiPolygon" else [union]) for h in p.interiors]
    qa["study_area_union"] = {"type": union.geom_type, "parts": u_parts, "holes": u_holes,
                              "valid": shapely.is_valid_reason(union),
                              "holes_detail": [{"area_m2": round(h.area, 1),
                                                "centroid_28191": [round(h.centroid.x, 1), round(h.centroid.y, 1)]}
                                               for h in union_holes]}

    # ---------- 6. areas ----------------------------------------------------
    geod = Geod(ellps="WGS84")
    to_wgs = TransformerGroup(TARGET, "EPSG:4326", always_xy=True).transformers[0]

    def geodesic_km2(g):
        return abs(geod.geometry_area_perimeter(shp_transform(to_wgs.transform, g))[0]) / 1e6

    access = json.loads((RAW.parent / "download_manifest.json").read_text(encoding="utf-8"))["access_datetime_utc"][:10]
    src = "PCBS Localities Palestine feature service (ArcGIS item 409614954a094c43ab5074ffa37bee3d)"
    loc["area_km2"] = (loc.geometry.area / 1e6).round(4)
    loc["area_km2_geodesic_check"] = [round(geodesic_km2(g), 4) for g in loc.geometry]
    loc["source"] = src
    loc["access_date"] = access
    loc = loc.drop(columns=["Shape__Area", "Shape__Length"], errors="ignore")  # Web-Mercator values, misleading
    loc = loc[["OBJECTID", "REGIONCODE", "DISTCODE", "GOVCODE", "LOCCODE", "NAMEAR", "NAMEEN", "NOTES",
               "area_km2", "area_km2_geodesic_check", "source", "access_date", "geometry"]].sort_values("LOCCODE")

    study = gpd.GeoDataFrame({
        "name": ["Nablus healthcare accessibility study area"],
        "loccodes": [",".join(sorted(codes))],
        "n_localities": [len(codes)],
        "area_km2": [round(union.area / 1e6, 4)],
        "area_km2_geodesic_check": [round(geodesic_km2(union), 4)],
        "source": [src], "access_date": [access],
        "method": ["Union (dissolve) of the 7 selected PCBS locality polygons, EPSG:28191"],
    }, geometry=[union], crs=TARGET)

    buf_geom = union.buffer(BUFFER_M, quad_segs=16)
    buffer = gpd.GeoDataFrame({
        "name": ["Study area + 3 km buffer"],
        "buffer_m": [BUFFER_M],
        "area_km2": [round(buf_geom.area / 1e6, 4)],
        "method": ["Planar buffer of study_area by 3000 m in EPSG:28191 (16 segments per quarter circle); includes the study area itself"],
    }, geometry=[buf_geom], crs=TARGET)
    qa["areas_km2"] = {r.LOCCODE: {"name": r.NAMEEN, "planar_28191": r.area_km2, "geodesic": r.area_km2_geodesic_check} for r in loc.itertuples()}
    qa["areas_km2"]["sum_of_localities"] = round(loc["area_km2"].sum(), 4)
    qa["areas_km2"]["study_area_union"] = study["area_km2"][0]
    qa["areas_km2"]["buffer_3km_total"] = buffer["area_km2"][0]
    qa["areas_km2"]["buffer_ring_only"] = round(buffer["area_km2"][0] - study["area_km2"][0], 4)

    # ---------- 7. write ----------------------------------------------------
    if GPKG.exists():
        sys.exit(f"STOP: {GPKG} already exists - not overwriting. Remove/rename it deliberately first.")
    GPKG.parent.mkdir(parents=True, exist_ok=True)
    loc.to_file(GPKG, layer="localities", driver="GPKG", engine="pyogrio")
    study.to_file(GPKG, layer="study_area", driver="GPKG", engine="pyogrio")
    buffer.to_file(GPKG, layer="study_area_buffer_3km", driver="GPKG", engine="pyogrio")

    QA_DIR.mkdir(parents=True, exist_ok=True)
    (QA_DIR / "step3_geometry_qa.json").write_text(json.dumps(qa, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(qa, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
