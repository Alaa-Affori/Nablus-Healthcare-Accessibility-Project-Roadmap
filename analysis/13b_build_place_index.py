"""
Build the offline place-name index used for natural-language location resolution (2026-12-15).

Sources (all already in the project, plus one new OSM download):
  * facilities  : the 158 eligible facilities of the 3 site types (data/processed/phase2 facilities_phase2, baseline)
  * streets     : named edges of the frozen Phase 1 Inclusive walking network (nablus_health.gpkg walk_inclusive_edges);
                  Arabic/English names that occur on the same edges are merged into one street (union-find)
  * localities  : the 7 PCBS study localities (nablus_health.gpkg localities); point = representative_point(), the same
                  point the app already used for these localities
  * OSM places  : data/raw/osm/2026-12-15/places/response_raw.json (landmarks, squares/roundabouts, universities,
                  schools, places of worship, neighbourhoods ...; analysis/13a_download_osm_places.py)
  * aliases     : data/processed/places/place_aliases.csv - hand-written alternative names. Each alias only points to an
                  object that exists in the sources above (never to coordinates); the build fails if a target is missing.

Output: data/processed/places/place_index.gpkg
  layer places       : one row per place, EPSG:28191 point = the representative point used for routing
  layer street_lines : merged street geometry (EPSG:28191) for intersections and "landmarks along this street"
  + place_index_manifest.json (counts, sources, sha256)
Raw files are read only. Re-running overwrites only the two output files above.
"""
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

import numpy as np
import pandas as pd
import pyogrio
import shapely
from shapely.ops import linemerge

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from mcp_server.engine import Engine, to28, to4326  # noqa: E402

MAIN = ROOT / "data/processed/nablus_health.gpkg"
RAW = ROOT / "data/raw/osm/2026-12-15/places/response_raw.json"
ALIASES = ROOT / "data/processed/places/place_aliases.csv"
OUT = ROOT / "data/processed/places/place_index.gpkg"
MAN = ROOT / "data/processed/places/place_index_manifest.json"
SITE_CATS = ("hospital", "primary_care", "pharmacy")
# names made only of these words are not usable as place names ("سوبر ماركت", "مسجد", "School" ...)
GENERIC = {"سوبر", "ماركت", "سوبرماركت", "مسجد", "جامع", "مدرسه", "مدرسة", "روضه", "روضة", "صيدليه", "صيدلية", "عياده", "عيادة",
           "supermarket", "market", "mosque", "school", "kindergarten", "pharmacy", "clinic", "church", "cemetery", "park", "shop",
           "مقبره", "مقبرة", "حديقه", "حديقة", "بنك", "bank", "fuel", "station", "محطه", "محطة", "ممر", "مشاة", "مشاه", "درج"}


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def tokens(s):
    import re
    s = re.sub("[ً-ْـ]", "", str(s)).lower()
    return re.findall(r"[^\W\d_]+", s)


def usable(name):
    t = tokens(name)
    return bool(t) and not all(x in GENERIC for x in t)


def derived_names(name_ar, name_en):
    """Locality names without the word 'camp' (e.g. 'مخيم عسكر )الجديد(' -> 'عسكر الجديد', "'Askar Camp (al Jadeed)" ->
    'Askar al Jadeed'): how people name the camps. Derived from the PCBS names, not invented."""
    out = []
    if isinstance(name_ar, str) and "مخيم" in name_ar:
        out.append(" ".join(name_ar.replace("مخيم", " ").replace("(", " ").replace(")", " ").split()))
    if isinstance(name_en, str) and "Camp" in name_en:
        out.append(" ".join(name_en.replace("Camp", " ").replace("(", " ").replace(")", " ").replace("'", "").split()))
    return [x for x in out if x]


def extent_m(g):
    """Largest dimension of the minimum rotated rectangle (m, EPSG:28191)."""
    if g.is_empty or g.geom_type == "Point":
        return 0.0
    r = shapely.minimum_rotated_rectangle(g)
    if r.geom_type != "Polygon":
        return float(g.length)
    x, y = r.exterior.coords.xy
    return float(max(np.hypot(np.diff(x), np.diff(y))))


def main():
    eng = Engine.get()
    study, extent = eng.study, eng.extent
    rows, lines = [], []

    def add(**r):
        p = r.pop("pt")
        ll = to4326(p)
        r.update({"lon": round(ll.x, 7), "lat": round(ll.y, 7), "in_study_area": bool(study.contains(p)),
                  "in_coverage": bool(extent.contains(p)), "geometry": p})
        r["names_json"] = json.dumps(sorted({n.strip() for n in r.pop("names") if isinstance(n, str) and n.strip()}), ensure_ascii=False)
        rows.append(r)

    # ---------------------------------------------------------------- facilities (3 site types, baseline-eligible)
    F = eng.F[(eng.F.eligible_baseline == 1) & (eng.F.category.isin(SITE_CATS))]
    for r in F.itertuples():
        names = [x for x in (r.name_ar, r.name_en) if isinstance(x, str) and x and usable(x)]
        add(place_id=f"fac:{r.fac_id}", kind="facility", subtype=r.category, category=r.category, fac_id=r.fac_id,
            name_ar=r.name_ar if isinstance(r.name_ar, str) else None, name_en=r.name_en if isinstance(r.name_en, str) else None,
            names=names, source="OSM 2026-12-13 (facilities_phase2, baseline-eligible)", osm_ref=f"{r.osm_type}/{r.osm_id}",
            osm_date=str(r.osm_date), extent_m=0.0, length_m=None, approximate=False, pt=r.geometry)

    # ---------------------------------------------------------------- streets (Inclusive network edges, merged by shared names)
    E = pyogrio.read_dataframe(MAIN, layer="walk_inclusive_edges", columns=["osm_way_id", "name", "name_ar", "name_en", "highway"])
    if E.crs.to_epsg() != 28191:
        E = E.to_crs(28191)
    parent = {}

    def find(a):
        while parent.setdefault(a, a) != a:
            parent[a] = parent[parent[a]]
            a = parent[a]
        return a

    def clean(v):
        return v.strip() if isinstance(v, str) and v.strip() else None

    # names that are settlement/locality names (e.g. "زواتا", "بيت وزن" written on the road through the village) are not
    # street names: they would merge unrelated streets and shadow the locality itself
    import re as _re
    nrm = lambda x: _re.sub(r"[\s'’`_\-()]+", " ", _re.sub("[أإآ]", "ا", _re.sub("[ً-ْـ]", "", str(x)))).replace("ة", "ه").replace("ى", "ي").strip().lower()
    js0 = json.loads(RAW.read_text(encoding="utf-8"))
    area_names = {nrm(n) for r in pyogrio.read_dataframe(MAIN, layer="localities", read_geometry=False).itertuples()
                  for n in [r.NAMEAR, r.NAMEEN] + derived_names(r.NAMEAR, r.NAMEEN)}
    area_names |= {nrm(el["tags"][k]) for el in js0["elements"] if el.get("tags", {}).get("place")
                   for k in ("name", "name:ar", "name:en") if el["tags"].get(k)}
    street_word = _re.compile(r"شارع|طريق|street|road|st\b|sharia", _re.I)
    nm_cols = []
    for r in E.itertuples():
        ns = [n for n in {clean(r.name), clean(r.name_ar), clean(r.name_en)} if n and (nrm(n) not in area_names or street_word.search(n))]
        nm_cols.append(ns)
        for a in ns[1:]:
            pa, pb = find(ns[0]), find(a)
            if pa != pb:
                parent[pb] = pa
        if ns:
            find(ns[0])
    groups = {}
    for i, ns in enumerate(nm_cols):
        if ns:
            groups.setdefault(find(ns[0]), {"names": set(), "idx": []})
            groups[find(ns[0])]["names"].update(ns)
            groups[find(ns[0])]["idx"].append(i)
    ar = lambda s: any("؀" <= ch <= "ۿ" for ch in s)
    for k, (root, g) in enumerate(sorted(groups.items(), key=lambda kv: -len(kv[1]["idx"]))):
        names = [n for n in g["names"] if usable(n)]
        if not names:
            continue
        geom = shapely.union_all(E.geometry.values[g["idx"]])
        merged = linemerge(geom) if geom.geom_type == "MultiLineString" else geom
        parts = list(merged.geoms) if hasattr(merged, "geoms") else [merged]
        longest = max(parts, key=lambda x: x.length)
        rep = longest.interpolate(0.5, normalized=True)
        name_ar = next((n for n in sorted(names, key=len) if ar(n)), None)
        name_en = next((n for n in sorted(names, key=len) if not ar(n)), None)
        pid = f"street:{k:04d}"
        add(place_id=pid, kind="street", subtype=E.highway.values[g["idx"][0]], category=None, fac_id=None, name_ar=name_ar,
            name_en=name_en, names=names, source="OSM 2026-12-13 (Phase 1 Inclusive walking network edges)",
            osm_ref=",".join(sorted({f"way/{int(w)}" for w in E.osm_way_id.values[g["idx"]] if pd.notna(w)})[:20]),
            osm_date="2026-12-13", extent_m=round(extent_m(geom), 1), length_m=round(float(geom.length), 1), approximate=True, pt=rep)
        lines.append({"place_id": pid, "n_parts": len(parts), "geometry": geom})

    # ---------------------------------------------------------------- 7 PCBS localities
    L = pyogrio.read_dataframe(MAIN, layer="localities")
    for r in L.itertuples():
        add(place_id=f"locality:{r.LOCCODE}", kind="locality", subtype="pcbs_locality", category=None, fac_id=None,
            name_ar=" ".join(r.NAMEAR.replace("(", " ").replace(")", " ").split()), name_en=r.NAMEEN,
            names=[r.NAMEAR, r.NAMEEN] + derived_names(r.NAMEAR, r.NAMEEN), source="PCBS localities (nablus_health.gpkg)",
            osm_ref=None, osm_date=None, extent_m=round(extent_m(r.geometry), 1), length_m=None, approximate=True,
            pt=r.geometry.representative_point())

    # ---------------------------------------------------------------- new OSM places download
    js = json.loads(RAW.read_text(encoding="utf-8"))
    snap = js.get("osm3s", {}).get("timestamp_osm_base", "")[:10]
    for el in js["elements"]:
        t = el.get("tags", {})
        names = [t.get(k) for k in ("name", "name:ar", "name:en", "alt_name", "alt_name:ar", "alt_name:en", "official_name",
                                    "official_name:ar", "official_name:en", "short_name", "old_name", "int_name")]
        names = [n for n in names if isinstance(n, str) and usable(n)]
        if not names:
            continue
        if el["type"] == "node":
            pt = to28(shapely.Point(el["lon"], el["lat"]))
            ext = 0.0
        else:
            c, b = el.get("center"), el.get("bounds")
            if not b and not c:
                continue
            if not c:                                   # Overpass returned only the bounding box: use its centre (approximate)
                c = {"lon": (b["minlon"] + b["maxlon"]) / 2, "lat": (b["minlat"] + b["maxlat"]) / 2}
            pt = to28(shapely.Point(c["lon"], c["lat"]))
            ext = extent_m(to28(shapely.box(b["minlon"], b["minlat"], b["maxlon"], b["maxlat"]))) if b else 0.0
        place = t.get("place")
        if place in ("suburb", "neighbourhood", "quarter", "city_block"):
            kind, approx = "neighbourhood", True
        elif place in ("city", "town", "village", "hamlet", "isolated_dwelling", "farm", "locality"):
            kind, approx = "settlement", True
        elif t.get("junction") in ("roundabout", "circular") or t.get("highway") == "mini_roundabout" or place == "square":
            kind, approx = "square", False
        elif t.get("amenity") in ("university", "college") or t.get("building") in ("university", "college"):
            kind, approx = "university", ext > 150
        else:
            kind, approx = "landmark", ext > 150
        sub = place or t.get("junction") or t.get("highway") if kind in ("neighbourhood", "settlement", "square") else \
            next((f"{k}={t[k]}" for k in ("amenity", "tourism", "historic", "leisure", "shop", "office", "building", "landuse") if k in t), "")
        name_ar = t.get("name:ar") or (t.get("name") if any("؀" <= ch <= "ۿ" for ch in t.get("name", "")) else None)
        name_en = t.get("name:en") or (t.get("name") if t.get("name") and not any("؀" <= ch <= "ۿ" for ch in t["name"]) else None)
        add(place_id=f"osm:{el['type']}/{el['id']}", kind=kind, subtype=sub, category=None, fac_id=None, name_ar=name_ar,
            name_en=name_en, names=names, source=f"OSM {snap} (named places download 2026-12-15)",
            osm_ref=f"{el['type']}/{el['id']}", osm_date=snap, extent_m=round(ext, 1), length_m=None, approximate=approx, pt=pt)

    P = pd.DataFrame(rows)
    # ---------------------------------------------------------------- curated aliases (targets must exist)
    A = pd.read_csv(ALIASES, encoding="utf-8")
    ali = {}
    for r in A.itertuples():
        tgt = r.target if r.target.startswith(("fac:", "osm:", "locality:", "street:")) else None
        if r.target.startswith("osmref:"):          # an index row built from that OSM object (e.g. a named road way)
            hit = P.loc[P.osm_ref == r.target[7:], "place_id"]
            tgt = hit.iloc[0] if len(hit) else None
        if tgt is None or tgt not in set(P.place_id):
            raise SystemExit(f"alias target not found in the index: {r.alias} -> {r.target}")
        ali.setdefault(tgt, []).append(r.alias)
    P["aliases_json"] = [json.dumps(ali.get(pid, []), ensure_ascii=False) for pid in P.place_id]
    P["n_names"] = [len(json.loads(n)) + len(json.loads(a)) for n, a in zip(P.names_json, P.aliases_json)]
    import geopandas as gpd
    G = gpd.GeoDataFrame(P, geometry="geometry", crs=28191)
    S = gpd.GeoDataFrame(pd.DataFrame(lines), geometry="geometry", crs=28191)
    OUT.unlink(missing_ok=True)
    pyogrio.write_dataframe(G, OUT, layer="places", driver="GPKG")
    pyogrio.write_dataframe(S, OUT, layer="street_lines", driver="GPKG", append=True)
    man = {"built": date.today().isoformat(), "script": "analysis/13b_build_place_index.py", "crs": "EPSG:28191",
           "counts": G.kind.value_counts().to_dict(), "counts_in_coverage": G[G.in_coverage].kind.value_counts().to_dict(),
           "aliases": int(len(A)), "sources": {"osm_places_raw": {"file": str(RAW.relative_to(ROOT)), "sha256": sha(RAW)},
                                               "aliases": {"file": str(ALIASES.relative_to(ROOT)), "sha256": sha(ALIASES)},
                                               "main_gpkg_layers": ["walk_inclusive_edges", "localities"],
                                               "facilities": "data/processed/phase2 facilities_phase2 (baseline, 3 site types)"},
           "output_sha256": sha(OUT)}
    MAN.write_text(json.dumps(man, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(man["counts"], ensure_ascii=False), json.dumps(man["counts_in_coverage"], ensure_ascii=False))


if __name__ == "__main__":
    main()
