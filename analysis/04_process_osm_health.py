"""
Step 4b - Process raw OSM healthcare data into EPSG:28191 layers of nablus_health.gpkg.

Inputs (read only):
  data/raw/osm/<date>/health/response_raw.json
  data/raw/osm/<date>/settlement_context/response_raw.json
  data/raw/wikidata/<date>/*.json
  data/processed/nablus_health.gpkg : study_area, study_area_buffer_3km   (Step 3, NOT modified)

Outputs (new layers only; script stops if any already exists):
  health_facilities              Point    one analysis point per facility (after high-confidence merges only)
  health_facility_footprints     Polygon  original outlines of facilities mapped as ways/relations (not clipped)
  context_health_buildings       Polygon  building=hospital|clinic outlines - context only, NEVER facilities
  emergency_ambulance_stations   Point    emergency=ambulance_station objects
  health_excluded                Point    nursing_home / social_facility / non-standard healthcare values
  context_settlements            Polygon  settlement polygons CONFIRMED via Wikidata (see rules below)
  health_dedup_log               table    every merge / flag decision
  data/processed/qa/step4_health_qa.json and step4_dedup_log.csv

Key rules (approved plan, Step 4):
  * Different healthcare types are never merged.
  * Auto-merge only node<->polygon pairs: same type AND node inside / <=10 m from polygon AND
    matching normalised names or one name missing AND the pairing is one-to-one. Everything else is flagged.
  * Arabic normalisation (comparison only, stored names never change):
      1. Unicode NFC composition (e.g. و + combining hamza -> ؤ, so decomposed text keeps its letter)
      2. remove bidi control marks and tatweel (U+0640)
      3. remove Arabic combining marks (diacritics, Unicode category Mn in U+0600-06FF),
         EXCEPT U+0653-U+0655 (madda / hamza above / hamza below), which are kept
      4. alef variants أ إ آ ٱ -> ا   (the ONLY letter-to-letter mapping)
      5. Latin lower-cased; punctuation -> space; whitespace collapsed
    ي ئ ى و ؤ ه ة are preserved and never converted into one another.
  * Original geometries are preserved (no clipping, no repair). Invalid geometries are reported.
  * settlement_flag = 1 only if the analysis point is inside a confirmed settlement polygon.

Run with QGIS's Python:
  ...\\OSGeo4W\\bin\\python-qgis-ltr.bat analysis\\04_process_osm_health.py 2026-12-13
"""
import datetime as dt
import difflib
import glob
import hashlib
import itertools
import json
import re
import sys
import unicodedata
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
import pandas as pd
import pyogrio
import shapely
from pyproj.transformer import TransformerGroup
from shapely.geometry import LineString, Point, Polygon
from shapely.ops import linemerge, polygonize, transform as shp_transform, unary_union

PROJECT = Path(__file__).resolve().parents[1]
DAY = sys.argv[1] if len(sys.argv) > 1 else "2026-12-13"
RAW_H = PROJECT / "data/raw/osm" / DAY / "health"
RAW_S = PROJECT / "data/raw/osm" / DAY / "settlement_context"
RAW_W = PROJECT / "data/raw/wikidata" / DAY
GPKG = PROJECT / "data/processed/nablus_health.gpkg"
QA_DIR = PROJECT / "data/processed/qa"
CRS = "EPSG:28191"

MAIN_AMENITY = {"hospital", "clinic", "doctors", "dentist", "pharmacy"}
EXCL_AMENITY = {"nursing_home", "social_facility"}
# healthcare=* values documented on the OSM wiki (Key:healthcare)
VALID_HC = {"hospital", "clinic", "doctor", "dentist", "pharmacy", "alternative", "audiologist", "birthing_centre",
            "birthing_center", "blood_bank", "blood_donation", "centre", "counselling", "dialysis", "hospice",
            "laboratory", "midwife", "nurse", "occupational_therapist", "optometrist", "physiotherapist",
            "podiatrist", "psychotherapist", "rehabilitation", "sample_collection", "speech_therapist",
            "vaccination_centre"}
HC_TO_TYPE = {"doctor": "doctors"}
SETTLEMENT_CLASSES = {"Israeli settlement", "Israeli outpost", "Nahal settlement"}
EXCLUDE_CLASSES = {"regional council of Israel"}     # jurisdictions, not settlement areas
REVIEW_KEYWORDS = {   # name hints that the mapped type may be wrong -> flag only, type is NOT changed
    "ambulance": ["إسعاف", "اسعاف", "ambulance"],
    "elderly_home": ["مسنين", "geriatric", "jeriatric", "elderly"],
    "administration": ["مديرية", "directorate", "وزارة"],
    "physiotherapy": ["علاج طبيعي", "العلاج الطبيعي", "physical therapy", "physiotherapy"],
    "health_centre": ["health center", "health centre", "مركز صحي", "emergency point", "emregency point"],
    "red_crescent": ["الهلال الأحمر", "الهلال الاحمر", "red crescent"],
}
GENERIC_WORDS = ["مستشفى", "المستشفى", "عيادة", "عيادات", "صيدلية", "صيدليه", "مركز", "مختبر", "مختبرات", "دكتور",
                 "الدكتور", "د", "طبيب", "hospital", "clinic", "pharmacy", "center", "centre", "dr", "doctor", "lab"]


# ---------------------------------------------------------------- helpers
def transformer():
    for t in TransformerGroup("EPSG:4326", CRS, always_xy=True).transformers:
        if "Palestine 1923 to WGS 84 (1)" in t.description and "Ballpark" not in t.description:
            return t
    sys.exit("STOP: datum transformation 'Palestine 1923 to WGS 84 (1)' unavailable")


TR = transformer()
ARABIC = re.compile(r"[؀-ۿ]")
LATIN = re.compile(r"[A-Za-z]")
BIDI = re.compile(r"[‎‏‪-‮⁦-⁩؜﻿]")
KEEP_MARKS = {"\u0653", "\u0654", "\u0655"}   # madda, hamza above, hamza below: never removed


def norm(s):
    """Conservative comparison key. Only alef variants are mapped; ي ئ ى و ؤ ه ة are preserved."""
    if not s:
        return ""
    s = unicodedata.normalize("NFC", s)
    s = BIDI.sub("", s).replace("\u0640", "")
    s = "".join(c for c in s if not ("\u0600" <= c <= "\u06ff" and unicodedata.category(c) == "Mn" and c not in KEEP_MARKS))
    s = re.sub("[\u0623\u0625\u0622\u0671]", "\u0627", s)
    s = s.lower()
    s = re.sub(r"[^\w\s]|_", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def strip_generic(n):
    toks = [t for t in n.split() if t not in GENERIC_WORDS]
    return " ".join(toks)


def names_of(tags):
    return {norm(tags.get(k)) for k in ("name", "name:ar", "name:en") if norm(tags.get(k))}


def names_match(a, b):
    return bool(a & b)


def best_similarity(a, b):
    """Similarity of the distinctive part of the names (generic words such as 'pharmacy' removed),
    so that a shared generic word cannot inflate the score."""
    best = 0.0
    for x, y in itertools.product(a, b):
        sx, sy = strip_generic(x), strip_generic(y)
        x2, y2 = (sx, sy) if sx and sy else (x, y)
        best = max(best, difflib.SequenceMatcher(None, x2, y2).ratio())
    return round(best, 3)


def geom_from_element(e):
    """Return (geometry_in_28191, geom_kind, issue) built from Overpass 'out geom'."""
    if e["type"] == "node":
        return shp_transform(TR.transform, Point(e["lon"], e["lat"])), "point", None
    if e["type"] == "way":
        coords = [(g["lon"], g["lat"]) for g in e.get("geometry", []) if g]
        closed = e["nodes"][0] == e["nodes"][-1]
        if closed and len(coords) >= 4:
            return shp_transform(TR.transform, Polygon(coords)), "polygon", None
        return shp_transform(TR.transform, LineString(coords)), "line", "open_way"
    # relation
    outers, inners = [], []
    for m in e.get("members", []):
        if m["type"] == "way" and m.get("geometry"):
            ls = LineString([(g["lon"], g["lat"]) for g in m["geometry"] if g])
            (inners if m.get("role") == "inner" else outers).append(ls)
    kind_issue = None if e.get("tags", {}).get("type") == "multipolygon" else "non_multipolygon_relation"
    polys_o = list(polygonize(linemerge(outers))) if outers else []
    polys_i = list(polygonize(linemerge(inners))) if inners else []
    if not polys_o:
        return None, "none", "relation_without_closed_outer"
    g = unary_union(polys_o)
    if polys_i:
        g = g.difference(unary_union(polys_i))
    return shp_transform(TR.transform, g), "polygon", kind_issue


def analysis_point(g, kind):
    if kind == "point":
        return g
    if kind == "line":
        return g.interpolate(0.5, normalized=True)
    return g.point_on_surface()


def layer_fingerprint(layer):
    df = gpd.read_file(GPKG, layer=layer, engine="pyogrio")
    h = hashlib.sha256()
    for _, r in df.sort_index().iterrows():
        h.update(shapely.to_wkb(r.geometry, hex=True).encode())
        h.update(json.dumps({k: (None if pd.isna(v) else str(v)) for k, v in r.drop("geometry").items()}, sort_keys=True).encode())
    return h.hexdigest()


# ---------------------------------------------------------------- main
def main():
    new_layers = ["health_facilities", "health_facility_footprints", "context_health_buildings",
                  "emergency_ambulance_stations", "health_excluded", "context_settlements", "health_dedup_log"]
    existing = [l[0] for l in pyogrio.list_layers(GPKG)]
    if clash := [l for l in new_layers if l in existing]:
        sys.exit(f"STOP: layers already exist, not overwriting: {clash}")
    step3 = ["localities", "study_area", "study_area_buffer_3km"]
    fp_before = {l: layer_fingerprint(l) for l in step3}

    study = gpd.read_file(GPKG, layer="study_area", engine="pyogrio").geometry.iloc[0]
    buffer = gpd.read_file(GPKG, layer="study_area_buffer_3km", engine="pyogrio").geometry.iloc[0]
    man_h = json.loads((RAW_H / "download_manifest.json").read_text(encoding="utf-8"))
    man_s = json.loads((RAW_S / "download_manifest.json").read_text(encoding="utf-8"))
    raw_h = json.loads((RAW_H / "response_raw.json").read_bytes())
    raw_s = json.loads((RAW_S / "response_raw.json").read_bytes())
    for man, folder in ((man_h, RAW_H), (man_s, RAW_S)):
        if hashlib.sha256((folder / "response_raw.json").read_bytes()).hexdigest() != man["sha256"]["response_raw.json"]:
            sys.exit(f"STOP: checksum mismatch for {folder}")
    dl_date = man_h["download_date"]
    snapshot = man_h["osm_snapshot_timestamp"]

    qa = {"run_utc": dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds"),
          "inputs": {"health": str(RAW_H.relative_to(PROJECT)), "settlement_context": str(RAW_S.relative_to(PROJECT)),
                     "osm_snapshot": snapshot, "download_date": dl_date},
          "transformation": {"description": TR.description, "accuracy_m": TR.accuracy},
          "raw_counts_by_type": dict(Counter(e["type"] for e in raw_h["elements"])),
          "raw_total": len(raw_h["elements"])}

    # ---------------- classify every raw element --------------------------
    recs, excluded_processing = [], []
    for e in raw_h["elements"]:
        t = e.get("tags", {})
        g, kind, issue = geom_from_element(e)
        oid = f"{e['type'][0].upper()}{e['id']}"
        if g is None:
            excluded_processing.append({"osm": oid, "reason": issue}); continue
        valid = shapely.is_valid_reason(g)
        am, hc = t.get("amenity"), t.get("healthcare")
        roles = []
        if am in EXCL_AMENITY or hc == "nursing_home":
            roles.append(("excluded", f"excluded category: amenity={am}" if am in EXCL_AMENITY else "excluded category: healthcare=nursing_home"))
        elif am in MAIN_AMENITY or hc in VALID_HC:
            roles.append(("main", None))
        elif hc is not None:
            roles.append(("excluded", f"non-standard healthcare value: healthcare={hc}"))
        if t.get("emergency") == "ambulance_station":
            roles.append(("ambulance", None))
        if t.get("building") in ("hospital", "clinic") and kind == "polygon":
            roles.append(("context_building", None))
        if not roles:
            excluded_processing.append({"osm": oid, "reason": "no matching role (unexpected tags)", "tags": t}); continue
        pt = analysis_point(g, kind)
        recs.append({"oid": oid, "e": e, "tags": t, "geom": g, "kind": kind, "issue": issue, "valid": valid,
                     "pt": pt, "roles": roles, "intersects_buffer": g.intersects(buffer)})

    outside = [r for r in recs if not r["intersects_buffer"]]
    for r in outside:
        excluded_processing.append({"osm": r["oid"], "reason": "geometry does not intersect study_area_buffer_3km",
                                    "name": r["tags"].get("name"), "roles": [x[0] for x in r["roles"]]})
    recs = [r for r in recs if r["intersects_buffer"]]

    def zone(pt):
        return "study_area" if study.contains(pt) else ("buffer_ring" if buffer.contains(pt) else "outside_buffer_point")

    def base_attrs(r):
        t = r["tags"]; name = t.get("name")
        name_ar = t.get("name:ar") or (name if name and ARABIC.search(name) and not LATIN.search(name) else None)
        name_en = t.get("name:en") or (name if name and LATIN.search(name) and not ARABIC.search(name) else None)
        return {"fac_id": r["oid"], "name_ar": name_ar, "name_en": name_en, "operator": t.get("operator"),
                "source": f"OpenStreetMap (ODbL) {r['e']['type']}/{r['e']['id']}",
                "osm_date": r["e"]["timestamp"][:10], "name_raw": name,
                "osm_type": r["e"]["type"], "osm_id": r["e"]["id"], "osm_version": r["e"].get("version"),
                "osm_timestamp": r["e"]["timestamp"], "amenity": t.get("amenity"), "healthcare": t.get("healthcare"),
                "healthcare_speciality": t.get("healthcare:speciality"), "operator_type": t.get("operator:type"),
                "emergency": t.get("emergency"), "opening_hours": t.get("opening_hours"),
                "geom_origin": r["e"]["type"], "geom_issue": r["issue"],
                "geom_valid": r["valid"], "location_zone": zone(r["pt"]),
                "tags_json": json.dumps(t, ensure_ascii=False), "download_date": dl_date}

    # ---------------- main facilities -------------------------------------
    main = []
    for r in recs:
        if not any(x[0] == "main" for x in r["roles"]):
            continue
        t = r["tags"]; am, hc = t.get("amenity"), t.get("healthcare")
        if am in MAIN_AMENITY:
            typ, src = am, "amenity"
        else:
            typ, src = HC_TO_TYPE.get(hc, hc), "healthcare"
        conflict = int(am in MAIN_AMENITY and hc is not None and HC_TO_TYPE.get(hc, hc) != am)
        a = base_attrs(r)
        a.update({"type": typ, "type_source": src, "tag_conflict": conflict,
                  "tag_conflict_detail": f"amenity={am} vs healthcare={hc}" if conflict else None})
        low = " ".join(filter(None, [t.get("name"), t.get("name:ar"), t.get("name:en")])).lower()
        notes = [k for k, kws in REVIEW_KEYWORDS.items() if any(kw.lower() in low for kw in kws)]
        if typ != "hospital":   # for non-hospitals only strong mismatch hints are relevant
            notes = [n for n in notes if n in ("ambulance", "elderly_home", "administration")]
        a["review_note"] = ";".join(f"name suggests {n}" for n in notes) or None
        if typ == "hospital":   # type is kept as tagged; this only marks reliability for hospital-specific analysis
            reasons = [f"name suggests {n}" for n in notes] + ([] if (t.get("name") or t.get("name:ar") or t.get("name:en")) else ["unnamed"])
            a["hospital_verification"] = "unverified" if reasons else "as_tagged"
            a["hospital_verification_reason"] = ";".join(reasons) or None
        main.append({"a": a, "r": r, "names": names_of(t), "pt": r["pt"], "merged": [], "merged_dates": []})

    # ---------------- Rule 2: node <-> polygon (same type) ----------------
    # All "flag" decisions are collected as pairs first; group IDs are assigned once at the end,
    # so a facility involved in several flagged pairs always ends up in ONE consistent dup_group.
    log, flag_pairs = [], []        # flag_pairs: dict(a, b, rule, conf, d, sim, reason)
    nodes = [m for m in main if m["r"]["kind"] == "point"]
    polys = [m for m in main if m["r"]["kind"] == "polygon"]
    cand = defaultdict(list)
    node_hits = defaultdict(list)
    for pi, p in enumerate(polys):
        for n in nodes:
            d = p["r"]["geom"].distance(n["r"]["geom"])
            if d <= 10:
                same_type = n["a"]["type"] == p["a"]["type"]
                name_ok = names_match(n["names"], p["names"]) or not n["names"] or not p["names"]
                cand[pi].append((n, d, same_type, name_ok))
                if same_type and name_ok:
                    node_hits[n["a"]["fac_id"]].append(pi)
    removed = set()
    for pi, lst in cand.items():
        p = polys[pi]
        good = [(n, d) for n, d, st, ok in lst if st and ok]
        for n, d, st, ok in lst:
            if not st:
                inside = p["r"]["geom"].contains(n["r"]["geom"])
                if inside:
                    n["a"]["within_fac_id"] = p["a"]["fac_id"]
                log.append({"dup_group": None, "rule": "R3 different type " + ("inside" if inside else "within 10 m of") + " facility polygon",
                            "fac_ids": f"{n['a']['fac_id']};{p['a']['fac_id']}", "types": f"{n['a']['type']};{p['a']['type']}",
                            "names": f"{n['a']['name_raw']} | {p['a']['name_raw']}", "distance_m": round(d, 2),
                            "name_match": None, "decision": "kept_separate",
                            "reason": "different healthcare types are never merged; " + ("within_fac_id set" if inside else "point is outside the polygon, within_fac_id NOT set"),
                            "reviewed": "pending"})
            elif not ok:
                flag_pairs.append({"a": n, "b": p, "rule": "R2 same type, point in/near polygon, names differ", "conf": "review",
                                   "d": d, "sim": best_similarity(n["names"], p["names"]),
                                   "reason": "names do not match after normalisation -> manual review"})
        if len(good) == 1 and len(node_hits[good[0][0]["a"]["fac_id"]]) == 1:
            n, d = good[0]
            inside = p["r"]["geom"].contains(n["r"]["geom"])
            conflicts = {}
            for k in ("name_ar", "name_en", "operator", "name_raw", "healthcare_speciality", "operator_type", "opening_hours"):
                pv, nv = p["a"].get(k), n["a"].get(k)
                if pv is None and nv is not None:
                    p["a"][k] = nv
                elif pv is not None and nv is not None and pv != nv:
                    conflicts[k] = {"kept (polygon)": pv, "node": nv}
            if inside:
                p["pt"] = n["pt"]
            p["merged"] = [p["a"]["fac_id"], n["a"]["fac_id"]]
            p["merged_dates"] = [p["a"]["osm_date"], n["a"]["osm_date"]]
            p["a"]["location_zone"] = zone(p["pt"])
            removed.add(n["a"]["fac_id"])
            log.append({"dup_group": None, "rule": "R2 high-confidence point/polygon merge",
                        "fac_ids": f"{p['a']['fac_id']};{n['a']['fac_id']}", "types": p["a"]["type"],
                        "names": f"{p['a']['name_raw']} | {n['a']['name_raw']}", "distance_m": round(d, 2),
                        "name_match": "match_or_missing", "decision": "merged",
                        "reason": f"same type; node {'inside' if inside else 'within 10 m of'} polygon; names match or one missing; one-to-one."
                                  f" Analysis point = {'node' if inside else 'polygon point_on_surface'}. Conflicts: {json.dumps(conflicts, ensure_ascii=False) if conflicts else 'none'}",
                        "reviewed": "pending"})
        elif good:   # more than one candidate (or node matching several polygons) -> not one-to-one
            for n, d in good:
                flag_pairs.append({"a": n, "b": p, "rule": "R2 ambiguous point/polygon (not one-to-one)", "conf": "review",
                                   "d": d, "sim": None, "reason": f"{len(good)} same-type points match this polygon -> no automatic merge, manual review"})
    final = [m for m in main if m["a"]["fac_id"] not in removed]
    by_id = {m["a"]["fac_id"]: m for m in final}

    # ---------------- Rule 3 (points inside facility polygons) -----------
    for m in final:
        if m["r"]["kind"] == "polygon" or m["a"].get("within_fac_id"):
            continue
        for p in polys:
            if p["a"]["fac_id"] in removed or p is m:
                continue
            if p["r"]["geom"].contains(m["pt"]) and p["a"]["type"] != m["a"]["type"]:
                m["a"]["within_fac_id"] = p["a"]["fac_id"]

    # ---------------- Rule 5: possible duplicates among final points ------
    r2_pairs = {frozenset((fp["a"]["a"]["fac_id"], fp["b"]["a"]["fac_id"])) for fp in flag_pairs}
    for a, b in itertools.combinations(final, 2):
        d = a["pt"].distance(b["pt"])
        if d > 200:
            continue
        same_type = a["a"]["type"] == b["a"]["type"]
        match = names_match(a["names"], b["names"])
        unnamed = not a["names"] or not b["names"]
        sim = best_similarity(a["names"], b["names"]) if not unnamed else None
        conf, rule = None, None
        if same_type and d <= 50 and match:
            conf, rule = "high", "R5 same type <=50 m, names equal"
        elif same_type and d <= 50 and unnamed:
            conf, rule = "medium", "R5 same type <=50 m, one/both unnamed"
        elif same_type and d <= 50 and sim is not None and sim >= 0.8:
            conf, rule = "medium", "R5b same type <=50 m, similar names (>=0.8)"
        elif same_type and d <= 200 and match:
            conf, rule = "low", "R5 same type 50-200 m, names equal"
        elif not same_type and d <= 50 and match:
            log.append({"dup_group": None, "rule": "Info: different types, same name <=50 m",
                        "fac_ids": f"{a['a']['fac_id']};{b['a']['fac_id']}", "types": f"{a['a']['type']};{b['a']['type']}",
                        "names": f"{a['a']['name_raw']} | {b['a']['name_raw']}", "distance_m": round(d, 2),
                        "name_match": 1.0, "decision": "kept_separate",
                        "reason": "different healthcare types are never merged (possible mis-tagging -> review)", "reviewed": "pending"})
            continue
        if conf and frozenset((a["a"]["fac_id"], b["a"]["fac_id"])) not in r2_pairs:
            flag_pairs.append({"a": a, "b": b, "rule": rule, "conf": conf, "d": d,
                               "sim": sim if sim is not None else ("equal" if match else "unnamed"),
                               "reason": f"possible duplicate ({conf}) - NOT merged, manual review"})

    # ---------------- assign consistent dup groups -------------------------
    parent = {}

    def find(x):
        parent.setdefault(x, x)
        while parent[x] != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x
    for fp in flag_pairs:
        parent[find(fp["a"]["a"]["fac_id"])] = find(fp["b"]["a"]["fac_id"])
    comps = defaultdict(set)
    for fp in flag_pairs:
        for x in (fp["a"], fp["b"]):
            comps[find(x["a"]["fac_id"])].add(x["a"]["fac_id"])
    rank = {"review": 4, "high": 3, "medium": 2, "low": 1}
    status_name = {"review": "review_point_polygon", "high": "possible_duplicate_high",
                   "medium": "possible_duplicate_medium", "low": "possible_duplicate_low"}
    ordered = sorted(comps.values(), key=lambda s: sorted(s)[0])
    gid_of = {}
    for i, members in enumerate(ordered, 1):
        g = f"D{i:03d}"
        confs = [fp["conf"] for fp in flag_pairs if fp["a"]["a"]["fac_id"] in members]
        status = status_name[max(confs, key=rank.get)]
        for k in members:
            gid_of[k] = g
            by_id[k]["a"]["dup_group"] = g
            by_id[k]["a"]["dup_status"] = status
    for fp in flag_pairs:
        A, B = fp["a"]["a"], fp["b"]["a"]
        log.append({"dup_group": gid_of[A["fac_id"]], "rule": fp["rule"], "fac_ids": f"{A['fac_id']};{B['fac_id']}",
                    "types": A["type"], "names": f"{A['name_raw']} | {B['name_raw']}",
                    "distance_m": round(fp["d"], 2), "name_match": fp["sim"], "decision": "flagged",
                    "reason": fp["reason"], "reviewed": "pending"})
    log.sort(key=lambda r: (r["dup_group"] is None, r["dup_group"] or "", r["rule"]))

    # ---------------- co-location (different types, same spot/building) ---
    ctx_buildings = [r for r in recs if any(x[0] == "context_building" for x in r["roles"])]
    coloc_parent = {}

    def cfind(x):
        coloc_parent.setdefault(x, x)
        while coloc_parent[x] != x:
            x = coloc_parent[x]
        return x
    containers = [(b["oid"], b["geom"]) for b in ctx_buildings] + [(p["a"]["fac_id"], p["r"]["geom"]) for p in polys if p["a"]["fac_id"] not in removed]
    for cid, cg in containers:
        inside = [m["a"]["fac_id"] for m in final if cg.contains(m["pt"])]
        for x, y in zip(inside, inside[1:]):
            coloc_parent[cfind(x)] = cfind(y)
    for a, b in itertools.combinations(final, 2):
        if a["a"]["type"] != b["a"]["type"] and a["pt"].distance(b["pt"]) <= 5:
            coloc_parent[cfind(a["a"]["fac_id"])] = cfind(b["a"]["fac_id"])
    cgroups = defaultdict(list)
    for k in coloc_parent:
        cgroups[cfind(k)].append(k)
    ci = 0
    for members in cgroups.values():
        if len(members) > 1:
            ci += 1
            for k in members:
                by_id[k]["a"]["colocated_group"] = f"C{ci:03d}"

    # ---------------- settlements (context, confirmed via Wikidata) -------
    ents, labels = {}, {}
    for f in sorted(glob.glob(str(RAW_W / "entities_*.json"))):
        ents.update(json.loads(Path(f).read_bytes())["entities"])
    for f in sorted(glob.glob(str(RAW_W / "p31_labels_*.json"))):
        for q, v in json.loads(Path(f).read_bytes())["entities"].items():
            labels[q] = v.get("labels", {}).get("en", {}).get("value")

    def p31(q):
        return [labels.get(c["mainsnak"]["datavalue"]["value"]["id"]) for c in ents.get(q, {}).get("claims", {}).get("P31", [])
                if c["mainsnak"].get("datavalue")]

    def qualifies(q):
        cl = set(filter(None, p31(q)))
        return bool(cl & SETTLEMENT_CLASSES) and not (cl & EXCLUDE_CLASSES), sorted(cl)

    s_nodes, s_polys = [], []
    for e in raw_s["elements"]:
        if e["type"] == "node":
            s_nodes.append((e, shp_transform(TR.transform, Point(e["lon"], e["lat"]))))
        else:
            g, kind, issue = geom_from_element(e)
            if g is not None and kind == "polygon":
                s_polys.append((e, g))
    settl_rows, unconfirmed, rejected = [], [], []
    for e, g in s_polys:
        if not g.intersects(buffer):
            continue
        t = e.get("tags", {})
        q = t.get("wikidata")
        ok, classes = qualifies(q) if q else (False, [])
        method, src_q = None, None
        if q and ok:
            method, src_q = f"polygon wikidata {q} P31: {', '.join(classes)}", q
        elif q and set(classes) & SETTLEMENT_CLASSES and set(classes) & EXCLUDE_CLASSES:
            rejected.append({"osm": f"{e['type']}/{e['id']}", "name": t.get("name"), "wikidata": q, "p31": classes,
                             "reason": "regional council jurisdiction, not a settlement area"})
            continue
        else:
            for ne, npt in s_nodes:
                nq = ne["tags"].get("wikidata")
                if nq and g.contains(npt) and norm(ne["tags"].get("name")) == norm(t.get("name")):
                    nok, ncl = qualifies(nq)
                    if nok:
                        method, src_q, classes = (f"contains same-name place node {ne['id']} with wikidata {nq} P31: {', '.join(ncl)}", nq, ncl)
                        break
        if method:
            settl_rows.append({"osm_type": e["type"], "osm_id": e["id"], "name": t.get("name"), "name_en": t.get("name:en"),
                               "landuse": t.get("landuse"), "place": t.get("place"), "boundary": t.get("boundary"),
                               "wikidata": src_q, "wikidata_p31": ", ".join(classes), "confirmation_method": method,
                               "osm_date": e["timestamp"][:10], "osm_version": e.get("version"),
                               "geom_valid": shapely.is_valid_reason(g),
                               "source": f"OpenStreetMap (ODbL) {e['type']}/{e['id']}; classification: Wikidata (CC0)",
                               "download_date": man_s["download_date"], "osm_snapshot": man_s["osm_snapshot_timestamp"],
                               "tags_json": json.dumps(t, ensure_ascii=False), "geometry": g})
        elif t.get("name") and (re.search(r"[֐-׿]", t.get("name", "")) or t.get("place") in ("hamlet", "farm")):
            unconfirmed.append({"osm": f"{e['type']}/{e['id']}", "name": t.get("name"), "name_en": t.get("name:en"),
                                "tags": {k: t[k] for k in t if k in ("landuse", "place", "wikidata")},
                                "reason": "no Wikidata confirmation available -> NOT used for settlement_flag"})
    settlements = gpd.GeoDataFrame(settl_rows, geometry="geometry", crs=CRS) if settl_rows else \
        gpd.GeoDataFrame(columns=["osm_type", "osm_id", "name", "geometry"], geometry="geometry", crs=CRS)
    for m in final:
        hit = [r for r in settl_rows if r["geometry"].contains(m["pt"])]
        m["a"]["settlement_flag"] = int(bool(hit))
        m["a"]["settlement_osm"] = ";".join(f"{r['osm_type']}/{r['osm_id']} {r['name']}" for r in hit) or None

    # ---------------- build output frames ---------------------------------
    cols = ["fac_id", "name_ar", "name_en", "type", "operator", "source", "osm_date", "name_raw", "type_source",
            "amenity", "healthcare", "healthcare_speciality", "operator_type", "emergency", "opening_hours",
            "osm_type", "osm_id", "osm_version", "osm_timestamp", "merged_osm_ids", "merged_osm_dates", "geom_origin",
            "location_zone", "in_study_area", "within_fac_id", "colocated_group", "dup_group", "dup_status",
            "tag_conflict", "tag_conflict_detail", "geom_issue", "geom_valid", "review_note",
            "hospital_verification", "hospital_verification_reason", "settlement_flag",
            "settlement_osm", "tags_json", "download_date"]
    rows = []
    for m in final:
        a = dict(m["a"])
        a["merged_osm_ids"] = ";".join(m["merged"]) or None
        a["merged_osm_dates"] = ";".join(m["merged_dates"]) or None
        a["in_study_area"] = int(a["location_zone"] == "study_area")
        a.setdefault("dup_status", "none")
        rows.append({**{c: a.get(c) for c in cols}, "geometry": m["pt"]})
    fac = gpd.GeoDataFrame(rows, geometry="geometry", crs=CRS).sort_values(["type", "fac_id"])

    fp_rows = []
    for p in polys:
        a = p["a"]
        merged_into = a["fac_id"]
        fp_rows.append({"fac_id": merged_into, "type": a["type"], "name_raw": a["name_raw"], "osm_type": a["osm_type"],
                        "osm_id": a["osm_id"], "osm_date": a["osm_date"], "geom_valid": a["geom_valid"],
                        "area_m2": round(p["r"]["geom"].area, 1), "clipped": 0,
                        "source": a["source"], "download_date": dl_date, "geometry": p["r"]["geom"]})
    footprints = gpd.GeoDataFrame(fp_rows, geometry="geometry", crs=CRS) if fp_rows else \
        gpd.GeoDataFrame(columns=["fac_id", "geometry"], geometry="geometry", crs=CRS)

    cb_rows = []
    for b in ctx_buildings:
        t = b["tags"]
        linked = [m["a"]["fac_id"] for m in final if b["geom"].contains(m["pt"])]
        cb_rows.append({"osm_type": b["e"]["type"], "osm_id": b["e"]["id"], "building": t.get("building"),
                        "name_raw": t.get("name"), "name_ar": t.get("name:ar"), "is_also_facility": int(any(x[0] == "main" for x in b["roles"])),
                        "linked_fac_ids": ";".join(linked) or None, "counted_as_facility": 0,
                        "osm_date": b["e"]["timestamp"][:10], "geom_valid": b["valid"], "area_m2": round(b["geom"].area, 1),
                        "source": f"OpenStreetMap (ODbL) {b['e']['type']}/{b['e']['id']}", "download_date": dl_date,
                        "tags_json": json.dumps(t, ensure_ascii=False), "geometry": b["geom"]})
    ctx_b = gpd.GeoDataFrame(cb_rows, geometry="geometry", crs=CRS) if cb_rows else \
        gpd.GeoDataFrame(columns=["osm_id", "geometry"], geometry="geometry", crs=CRS)

    def point_layer(role):
        out = []
        for r in recs:
            rr = [x for x in r["roles"] if x[0] == role]
            if rr:
                a = base_attrs(r)
                a["exclusion_reason"] = rr[0][1]
                out.append({**a, "geometry": r["pt"]})
        return gpd.GeoDataFrame(out, geometry="geometry", crs=CRS) if out else None

    excl = point_layer("excluded")
    amb = point_layer("ambulance")

    log_df = pd.DataFrame(log, columns=["dup_group", "rule", "fac_ids", "types", "names", "distance_m", "name_match",
                                        "decision", "reason", "reviewed"])

    # ---------------- write ------------------------------------------------
    fac.to_file(GPKG, layer="health_facilities", driver="GPKG", engine="pyogrio")
    footprints.to_file(GPKG, layer="health_facility_footprints", driver="GPKG", engine="pyogrio")
    ctx_b.to_file(GPKG, layer="context_health_buildings", driver="GPKG", engine="pyogrio")
    settlements.to_file(GPKG, layer="context_settlements", driver="GPKG", engine="pyogrio")
    if excl is not None:
        excl.to_file(GPKG, layer="health_excluded", driver="GPKG", engine="pyogrio")
    amb_cols = list(fac.columns.drop("geometry"))
    if amb is not None:
        amb.to_file(GPKG, layer="emergency_ambulance_stations", driver="GPKG", engine="pyogrio")
    else:   # create the (empty) layer so the structure exists
        empty = gpd.GeoDataFrame({c: pd.Series(dtype="object") for c in ["fac_id", "name_ar", "name_en", "operator", "source", "osm_date"]},
                                 geometry=gpd.GeoSeries([], crs=CRS), crs=CRS)
        pyogrio.write_dataframe(empty, GPKG, layer="emergency_ambulance_stations", driver="GPKG", geometry_type="Point")
    pyogrio.write_dataframe(log_df.astype(str).replace({"None": None, "nan": None}), GPKG, layer="health_dedup_log", driver="GPKG")
    QA_DIR.mkdir(parents=True, exist_ok=True)
    log_df.to_csv(QA_DIR / "step4_dedup_log.csv", index=False, encoding="utf-8-sig")

    fp_after = {l: layer_fingerprint(l) for l in step3}

    # ---------------- QA ---------------------------------------------------
    qa.update({
        "objects_outside_buffer_or_unprocessed": excluded_processing,
        "role_counts_in_buffer": dict(Counter(x[0] for r in recs for x in r["roles"])),
        "main_before_merge": len(main), "main_after_merge": len(fac),
        "facilities_by_osm_type": dict(Counter(fac["osm_type"])),
        "facilities_by_type": dict(Counter(fac["type"])),
        "facilities_by_zone": dict(Counter(fac["location_zone"])),
        "facilities_by_type_and_zone": {f"{k[0]} | {k[1]}": v for k, v in Counter(zip(fac["type"], fac["location_zone"])).items()},
        "missing_names": {"no name at all": int(fac[["name_raw", "name_ar", "name_en"]].isna().all(axis=1).sum()),
                          "name_ar missing": int(fac["name_ar"].isna().sum()),
                          "name_en missing": int(fac["name_en"].isna().sum()),
                          "operator missing": int(fac["operator"].isna().sum())},
        "invalid_geometries": {"facilities_original": [{"fac_id": m["a"]["fac_id"], "reason": m["a"]["geom_valid"]} for m in main if m["a"]["geom_valid"] != "Valid Geometry"],
                               "context_buildings": [r["osm_id"] for r in cb_rows if r["geom_valid"] != "Valid Geometry"],
                               "settlements": [r["osm_id"] for r in settl_rows if r["geom_valid"] != "Valid Geometry"]},
        "geom_issues": dict(Counter(filter(None, fac["geom_issue"]))),
        "tag_conflicts": fac.loc[fac["tag_conflict"] == 1, ["fac_id", "name_raw", "tag_conflict_detail"]].to_dict("records"),
        "review_notes": fac.loc[fac["review_note"].notna(), ["fac_id", "type", "name_raw", "review_note"]].to_dict("records"),
        "hospital_verification": {"counts": dict(Counter(fac.loc[fac["type"] == "hospital", "hospital_verification"])),
                                  "unverified": fac.loc[fac["hospital_verification"] == "unverified",
                                                        ["fac_id", "name_raw", "hospital_verification_reason", "location_zone"]].to_dict("records")},
        "name_normalisation": "NFC; remove bidi marks, tatweel and Arabic combining marks except U+0653-0655; alef variants -> ا; "
                              "Latin lower-case; punctuation/whitespace collapsed. ي ئ ى و ؤ ه ة preserved.",
        "dedup": {"decisions": dict(Counter(log_df["decision"])) if len(log_df) else {},
                  "rules": dict(Counter(log_df["rule"])) if len(log_df) else {},
                  "dup_groups": int(fac["dup_group"].nunique()),
                  "facilities_in_dup_groups": int(fac["dup_group"].notna().sum()),
                  "dup_status_counts": dict(Counter(fac["dup_status"])),
                  "colocated_groups": int(fac["colocated_group"].nunique()),
                  "within_fac_id_set": int(fac["within_fac_id"].notna().sum())},
        "settlements": {"confirmed_polygons_in_buffer": len(settl_rows),
                        "confirmed": [{k: r[k] for k in ("osm_type", "osm_id", "name", "name_en", "wikidata", "confirmation_method")} for r in settl_rows],
                        "rejected": rejected, "unconfirmed_candidates": unconfirmed,
                        "facilities_with_settlement_flag": int(fac["settlement_flag"].sum()),
                        "flagged": fac.loc[fac["settlement_flag"] == 1, ["fac_id", "type", "name_raw", "settlement_osm"]].to_dict("records")},
        "excluded_layer": excl[["fac_id", "name_raw", "amenity", "exclusion_reason", "location_zone"]].to_dict("records") if excl is not None else [],
        "ambulance_stations": 0 if amb is None else len(amb),
        "context_health_buildings": [{k: r[k] for k in ("osm_type", "osm_id", "building", "name_raw", "is_also_facility", "linked_fac_ids")} for r in cb_rows],
        "footprints": len(footprints),
        "step3_layers_unchanged": fp_before == fp_after,
    })
    (QA_DIR / "step4_health_qa.json").write_text(json.dumps(qa, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    print(json.dumps({k: qa[k] for k in qa if k not in ("objects_outside_buffer_or_unprocessed",)}, ensure_ascii=False, indent=1, default=str))
    print("objects outside buffer / unprocessed:", len(excluded_processing))


if __name__ == "__main__":
    main()
