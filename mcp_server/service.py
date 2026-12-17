"""
Tool logic of the Nablus healthcare-accessibility MCP server (READ-ONLY, no side effects).
Each public function returns a plain dict (the MCP layer in server.py wraps it in a typed ToolResponse).
"""
from __future__ import annotations

import math

import numpy as np
import pandas as pd
import shapely
from scipy.spatial import cKDTree
from shapely.ops import substring

from .engine import (CATEGORIES, COMMON_LIMITS, DUNAM_M2, MODELS, NETWORK_NOTE, OSM_SNAPSHOT, POP_REF, SPEED_MAX,
                     SPEED_MIN, V_PRIMARY, Engine, ToolError, gj, norm_text, resolve_category, to28)

SOURCES = {
    "osm": {"name": "OpenStreetMap contributors (ODbL)", "date": "2026-12-13", "use": "walking networks, health facilities"},
    "pcbs": {"name": "PCBS – Projected Mid-Year Population for Nablus Governorate by Locality 2017-2021",
             "url": "https://www.pcbs.gov.ps/Portals/_Rainbow/Documents/Nablus.xlsx", "retrieved": "2026-12-13",
             "type": "projection (based on the 2017 census)"},
    "ghs": {"name": "GHS-POP R2023A epoch 2020 (European Commission JRC)", "use": "distribution of PCBS 2020 totals inside localities"},
    "fabdem": {"name": "FABDEM V1-2 (University of Bristol)", "use": "directional slope (Tobler) for walk_terrain"},
    "boundaries": {"name": "PCBS locality polygons (project GeoPackage)", "crs": "EPSG:28191"},
    "places": {"name": "Offline place-name index (data/processed/places/place_index.gpkg)",
               "built_from": "OSM facilities + Phase 1 street names (2026-12-13), OSM named places (2026-12-15), PCBS localities, "
                             "hand-written aliases that point only to existing objects"},
}
REF = {"population": "2020 (PCBS projection)", "network": "2026-12-13 (OSM)", "facilities": "2026-12-13 (OSM)"}
MODEL_NOTE = {
    "straight": "Straight-line (Euclidean) distance in EPSG:28191; ignores the network.",
    "network_distance": "Shortest walking-network distance incl. straight access connectors at both ends.",
    "walk_constant": "Network distance / constant walking speed (M2).",
    "walk_terrain": "Directional Tobler-adjusted walking time on FABDEM ~10 m profile subsegments, v(s)=v_flat·f(s)/f(0), "
                    "f(s)=6·exp(-3.5·|s+0.05|) (M3); connectors flat.",
}
SPEED_NOTE = (f"Walking speed default {V_PRIMARY} m/s = median of 20-69 y sex×decade means in Bohannon & Andrews (2011); "
              "slower reference 0.94 m/s (women 80-99 y). Tobler (1993) is a hiking function, not locally validated.")


def envelope(tool, query, results, *, status="ok", units=None, model=None, version=None, warnings=(), geojson=None,
             extra_limits=(), assumptions=(), sources=("osm", "pcbs", "ghs")):
    return {"tool": tool, "status": status, "query": query, "results": results, "units": units or {},
            "model": model, "network_version": ({"version": version, "description": NETWORK_NOTE[version]} if version else None),
            "data_sources": [SOURCES[s] for s in sources], "reference_dates": REF,
            "assumptions": list(assumptions), "limitations": list(extra_limits) + COMMON_LIMITS, "warnings": list(warnings),
            "geojson": geojson}


def search_documents(question: str, k: int = 5):
    """Keyword search in the Nablus document collection (mcp_server/rag.py): quoted passages with document, year and PDF page."""
    from . import rag
    if not (question or "").strip():
        raise ToolError("invalid_parameters", "question must not be empty.")
    if not rag.available():
        raise ToolError("document_index_missing", "The document index is not built: run analysis/14a_download_nablus_documents.py, "
                        "then analysis/14b_build_document_index.py.")
    r = rag.search(question, k=k)
    out = envelope("search_documents", {"question": question, "k": k},
                   {"passages": r["passages"], "coverage": r["coverage"], "reason": r["reason"]}, status=r["status"],
                   model="BM25 keyword search with an Arabic-English glossary (no AI model)", sources=())
    seen = {p["doc_id"]: p for p in r["passages"]}
    out["data_sources"] = [{k2: p[k2] for k2 in ("doc_id", "title", "publisher", "year", "url")} for p in seen.values()]
    out["reference_dates"] = {}
    out["limitations"] = ["'ok' means relevant passages were found, not that they contain the answer.",
                          "Plans describe proposed projects, not completed ones. Each statement is as of its document's year.",
                          "Digits can be scrambled in passages marked digits_unreliable: check the page."]
    return out


def _speed(v):
    if v is None:
        return V_PRIMARY
    if not (SPEED_MIN <= v <= SPEED_MAX):
        raise ToolError("invalid_parameters", f"speed_m_s must be within [{SPEED_MIN}, {SPEED_MAX}] m/s.")
    return float(v)


def _model(method):
    if method not in MODELS:
        raise ToolError("invalid_parameters", f"method must be one of {MODELS}.")
    return method


def _threshold(value, unit, method):
    if unit not in ("m", "min"):
        raise ToolError("invalid_parameters", "unit must be 'm' or 'min'.")
    if not (isinstance(value, (int, float)) and math.isfinite(value) and value > 0):
        raise ToolError("invalid_parameters", "threshold must be a positive number.")
    if unit == "min" and method in ("straight", "network_distance"):
        raise ToolError("invalid_parameters", "Minute thresholds need method walk_constant or walk_terrain.")
    if unit == "m" and method in ("walk_constant", "walk_terrain"):
        raise ToolError("invalid_parameters", "Metre thresholds need method straight or network_distance.")
    if (unit == "min" and value > 180) or (unit == "m" and value > 20000):
        raise ToolError("invalid_parameters", "Threshold too large (max 180 min or 20,000 m).")
    return float(value)


def _weight(method):
    return "eq" if method == "walk_terrain" else "w"


def _clean(v):
    return None if v is None or (isinstance(v, float) and math.isnan(v)) or v == "" else v


def _fac_props(r):
    return {"fac_id": r.fac_id, "name_ar": _clean(r.name_ar) or "(no Arabic name in OSM)", "name_en": _clean(r.name_en) or "(no English name in OSM)", "category": r.category, "osm_type_tag": r.type,
            "operator": r.operator if isinstance(r.operator, str) and r.operator else "unknown (not tagged in OSM)",
            "operational_status": "unknown (OSM records existence, not operation)", "locality": r.locality,
            "loccode": r.loccode, "osm_last_edit": r.osm_date, "eligible_baseline": int(r.eligible_baseline),
            "eligibility_note": _clean(r.eligibility_reason)}


def _fc(features):
    return {"type": "FeatureCollection", "crs_note": "EPSG:4326 lon/lat", "features": features}


def _feat(geom28, props):
    return {"type": "Feature", "geometry": gj(geom28), "properties": props}


# ============================================================================================ origins (dynamic)
def origin_costs(eng: Engine, ver, cat, elig, weight):
    key = ("origin", ver, cat, elig, weight)
    with eng.lock:
        if key in eng.cache:
            return eng.cache[key]
    net = eng.net(ver)
    m = net.matrix(cat, elig, weight)
    S = eng.SC[(eng.SC.version == ver) & (eng.SC.kind == "origin")].set_index("point_id").loc[eng.O.origin_id]
    uid2idx = dict(zip(net.E.physical_edge_uid, net.E.index))
    e = S.physical_edge_uid.map(uid2idx).values.astype(int)
    a, b, s0, s1, c = net.locate(e, S.offset_m.values)
    ca, cb = c["w" if weight == "w" else "eq"]
    snapped = (S.snap_status == "snapped").values
    if m is None:
        cost = np.full(len(S), np.nan)
        fac = np.full(len(S), None, dtype=object)
        status = np.where(snapped, "no_facility_snapped", "unsnapped")
    else:
        ta, tb = ca + m["Dmin"][a], cb + m["Dmin"][b]
        side = np.where(ta <= tb, a, b)
        raw = S.connector_m.values + np.minimum(ta, tb)
        fin = np.isfinite(raw)
        cost = np.where(snapped & fin, raw, np.nan)
        ids = np.array([f[0] for f in m["facs"]] + [None], dtype=object)
        fac = np.where(snapped & fin, ids[np.where(fin, m["arg"][side], len(m["facs"]))], None)
        status = np.where(~snapped, "unsnapped", np.where(fin, "reachable", "unreachable_in_modeled_network"))
    out = {"cost": cost, "fac": fac, "status": status, "connector_m": S.connector_m.values}
    with eng.lock:
        eng.cache[key] = out
    return out


def origin_values(eng, method, ver, cat, elig, speed):
    """Per-origin value in metres (straight/network) or minutes (walk models) + status."""
    if method == "straight":
        fac = eng.facilities(cat, elig)
        if fac.empty:
            return np.full(len(eng.O), np.nan), np.full(len(eng.O), "no_facility"), None
        d, i = cKDTree(np.c_[fac.geometry.x, fac.geometry.y]).query(
            np.c_[eng.O.geometry.x, eng.O.geometry.y])
        return d, np.full(len(eng.O), "reachable"), fac.fac_id.values[i]
    oc = origin_costs(eng, ver, cat, elig, _weight(method))
    v = oc["cost"] if method == "network_distance" else oc["cost"] / speed / 60.0
    return v, oc["status"], oc["fac"]


def _area_mask(eng, area):
    if area is None:
        return np.ones(len(eng.O), bool), "all 7 study localities"
    if area["type"] == "locality":
        return (eng.O.loccode == area["loccode"]).values, area["label"]
    return shapely.contains_xy(area["geom"], eng.O.geometry.x.values, eng.O.geometry.y.values), area["label"]


# ============================================================================================ tools
def find_facilities(categories=None, point=None, radius_m=None, polygon=None, locality=None,
                    distance_method="straight", network_version="inclusive", eligibility="baseline"):
    eng = Engine.get()
    cats = [resolve_category(c) for c in (categories or CATEGORIES)]
    area = eng.area(point, radius_m, polygon, locality)
    if distance_method not in ("straight", "network_distance"):
        raise ToolError("invalid_parameters", "distance_method must be 'straight' or 'network_distance'.")
    if distance_method == "network_distance" and area["type"] != "point_radius":
        raise ToolError("invalid_parameters", "network_distance needs a point + radius_m area.")
    warns = list(area["warnings"])
    rows, feats = [], []
    snap = None
    if area["type"] == "point_radius" and distance_method == "network_distance":
        net = eng.net(network_version)
        snap = net.snap(area["point"])
        if snap.snap_status != "snapped":
            raise ToolError("unsnapped_location", f"The point is {snap.connector_m:.0f} m from the nearest {network_version} "
                            f"walking edge (threshold {eng.thr_origin:.1f} m); network distance is not computed. "
                            "Use distance_method='straight' for a straight-line answer.", connector_m=round(float(snap.connector_m), 1))
    for cat in cats:
        fac = eng.facilities(cat, eligibility)
        if area["type"] == "point_radius":
            d = fac.geometry.distance(area["point"]).values
            if distance_method == "straight":
                keep = d <= area["radius_m"]
                nd = np.full(len(fac), np.nan)
            else:
                tot, _ = net.point_costs(snap, cat, eligibility, "w")
                ids = [f[0] for f in net.matrix(cat, eligibility, "w")["facs"]] if tot is not None else []
                nmap = dict(zip(ids, tot)) if tot is not None else {}
                nd = np.array([nmap.get(f, np.nan) for f in fac.fac_id])
                keep = np.isfinite(nd) & (nd <= area["radius_m"])
            sub = fac[keep]
            dd, nn = d[keep], nd[keep]
        else:
            m = shapely.contains_xy(area["geom"], fac.geometry.x.values, fac.geometry.y.values)
            sub, dd, nn = fac[m], np.full(m.sum(), np.nan), np.full(m.sum(), np.nan)
        for r, d1, n1 in zip(sub.itertuples(), dd, nn):
            pr = _fac_props(r)
            pr["straight_distance_m"] = None if np.isnan(d1) else round(float(d1), 1)
            pr["network_distance_m"] = None if np.isnan(n1) else round(float(n1), 1)
            rows.append(pr)
            feats.append(_feat(r.geometry, pr))
    key = "network_distance_m" if distance_method == "network_distance" else "straight_distance_m"
    rows.sort(key=lambda x: (x[key] is None, x[key] or 0))
    counts = {c: sum(1 for r in rows if r["category"] == c) for c in cats}
    if area["type"] in ("polygon", "locality") or distance_method == "straight":
        feats.insert(0, _feat(area["geom"], {"role": "query_area", "note": (
            "display-only straight-line radius (NOT a walking service area)" if area["type"] == "point_radius" else area["label"])}))
    status = "ok" if rows else "no_results"
    if not rows:
        warns.append("No mapped facilities of the requested categories in this area (OSM 2026-12-13).")
    unknown_op = sum(1 for r in rows if r["operator"].startswith("unknown"))
    return envelope("find_facilities", {"categories": cats, "area": area["label"], "distance_method": distance_method,
                                        "network_version": network_version if distance_method != "straight" else None,
                                        "eligibility": eligibility},
                    {"count_total": len(rows), "count_by_category": counts, "operators_unknown": unknown_op, "facilities": rows},
                    status=status, units={"distance": "m"}, model=MODEL_NOTE[distance_method],
                    version=network_version if distance_method != "straight" else None, warnings=warns, geojson=_fc(feats),
                    sources=("osm", "boundaries"))


def nearest_facility(point, category, method="network_distance", network_version="inclusive", k=3, speed_m_s=None,
                     eligibility="baseline", include_routes=True):
    eng = Engine.get()
    cat = resolve_category(category)
    method = _model(method)
    v = _speed(speed_m_s)
    if not (1 <= int(k) <= 20):
        raise ToolError("invalid_parameters", "k must be 1..20.")
    p, warns = eng.point(point["lon"], point["lat"])
    fac = eng.facilities(cat, eligibility).set_index("fac_id", drop=False)
    if fac.empty:
        return envelope("nearest_facility", {"category": cat}, {"facilities": []}, status="no_results",
                        warnings=["No mapped facilities in this category."], sources=("osm",))
    net = eng.net(network_version)
    snap = net.snap(p)
    snapped = snap.snap_status == "snapped"
    straight = fac.geometry.distance(p)
    nets = {}
    if snapped:
        for wname in ("w", "eq"):
            tot, info = net.point_costs(snap, cat, eligibility, wname)
            if tot is not None:
                ids = [f[0] for f in info["m"]["facs"]]
                nets[wname] = (dict(zip(ids, tot)), info, ids)
    else:
        warns.append(f"Location not snapped: nearest {network_version} walking edge is {snap.connector_m:.0f} m away "
                     f"(threshold {eng.thr_origin:.1f} m). Network distances and times are not computed.")
        if method != "straight":
            return envelope("nearest_facility", {"point": point, "category": cat, "method": method}, {"snap": {
                "status": "unsnapped", "connector_m": round(float(snap.connector_m), 1)}}, status="unsnapped_location",
                version=network_version, warnings=warns, sources=("osm",))
    rows = []
    for fid, r in fac.iterrows():
        nd = nets.get("w", ({}, None, None))[0].get(fid, np.nan) if snapped else np.nan
        ne = nets.get("eq", ({}, None, None))[0].get(fid, np.nan) if snapped else np.nan
        net_status = ("facility_not_snapped" if fid in net.matrix(cat, eligibility, "w")["unsnapped"] else
                      ("reachable" if np.isfinite(nd) else "unreachable_in_modeled_network")) if snapped else "location_unsnapped"
        pr = _fac_props(r)
        pr.update({"straight_distance_m": round(float(straight[fid]), 1),
                   "network_distance_m": round(float(nd), 1) if np.isfinite(nd) else None,
                   "walk_constant_min": round(float(nd) / v / 60, 2) if np.isfinite(nd) else None,
                   "walk_terrain_min": round(float(ne) / v / 60, 2) if np.isfinite(ne) else None,
                   "network_status": net_status})
        rows.append(pr)
    key = {"straight": "straight_distance_m", "network_distance": "network_distance_m", "walk_constant": "walk_constant_min",
           "walk_terrain": "walk_terrain_min"}[method]
    rows.sort(key=lambda x: (x[key] is None, x[key] if x[key] is not None else 0))
    rows = rows[:int(k)]
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    feats = [_feat(p, {"role": "query_location"})]
    if snapped:
        feats.append(_feat(shapely.Point(snap.snap_x, snap.snap_y), {"role": "snap_point", "connector_m": round(float(snap.connector_m), 1),
                                                                      "ambiguous_component": int(snap.ambiguous_component)}))
    route_w = "eq" if method == "walk_terrain" else "w"
    for r in rows:
        feats.append(_feat(fac.geometry[r["fac_id"]], {"role": "facility", "rank": r["rank"], **r}))
        if include_routes and snapped and route_w in nets and r["fac_id"] in nets[route_w][0] and np.isfinite(nets[route_w][0][r["fac_id"]]):
            _, info, ids = nets[route_w]
            pieces = net.route(p, snap, ids.index(r["fac_id"]), info, route_w)
            plen = sum(g.length for _, g in pieces)
            r["route_length_m"] = round(plen, 1)
            for kind, g in pieces:
                feats.append(_feat(g, {"role": "route", "rank": r["rank"], "fac_id": r["fac_id"], "segment": kind,
                                       "assumed_connection": kind != "network", "length_m": round(g.length, 1)}))
    if snapped and int(snap.ambiguous_component):
        warns.append("Snap is ambiguous: an edge of another network component lies within 10 m of the nearest edge.")
    status = "ok"
    if method != "straight" and all(r[key] is None for r in rows):
        status = "no_reachable_facility"
        warns.append("No facility of this category is connected to the snapped location in the modeled network "
                     "(disconnected in the modeled network; this is a data/model limitation, not proof of inaccessibility).")
    return envelope("nearest_facility", {"point": point, "category": cat, "method": method, "k": int(k), "speed_m_s": v,
                                         "eligibility": eligibility},
                    {"snap": {"status": snap.snap_status, "connector_m": round(float(snap.connector_m), 1),
                              "component_id": snap.component_id}, "ranked_by": key, "facilities": rows},
                    status=status, units={"distance": "m", "time": "min", "speed": "m/s"}, model=MODEL_NOTE[method],
                    version=network_version, warnings=warns, geojson=_fc(feats), assumptions=[SPEED_NOTE],
                    sources=("osm", "fabdem"))


def _covered_lines(net, m, weight, Lq):
    """Network locations from which the nearest facility is within Lq (partial parts interpolated)."""
    pa, pb, e_, s0, s1 = net.parts["a"], net.parts["b"], net.parts["e"], net.parts["s0"], net.parts["s1"]
    Da, Db = m["Dmin"][pa], m["Dmin"][pb]
    off = net.pr["off"][e_]
    if weight == "w":
        F_, R_ = net.pr["Df"], net.pr["Df"]
    else:
        F_, R_ = net.pr["Ef"], net.pr["Er"]
    R0 = np.interp(off + s0, net.pr["G"], R_)
    F1 = np.interp(off + s1, net.pr["G"], F_)
    with np.errstate(invalid="ignore"):
        xa = np.clip(np.interp(R0 + Lq - Da, R_, net.pr["G"]) - off, s0, s1)
        xb = np.clip(np.interp(F1 - (Lq - Db), F_, net.pr["G"]) - off, s0, s1)
    ina, inb = Da <= Lq, Db <= Lq
    pieces = []
    for j in np.flatnonzero(ina | inb):
        g = net.E.geometry.values[e_[j]]
        if (ina[j] and inb[j] and xa[j] >= xb[j]) or (ina[j] and xa[j] >= s1[j]) or (inb[j] and xb[j] <= s0[j]):
            pieces.append(substring(g, s0[j], s1[j]))
            continue
        if ina[j] and xa[j] > s0[j]:
            pieces.append(substring(g, s0[j], xa[j]))
        if inb[j] and xb[j] < s1[j]:
            pieces.append(substring(g, xb[j], s1[j]))
    return shapely.MultiLineString([q for q in pieces if q.length > 0])



def service_area(category, threshold, unit="min", method="walk_terrain", network_version="inclusive", speed_m_s=None,
                 eligibility="baseline", locality=None, polygon=None, include_geometry=True, simplify_m=0.0):
    eng = Engine.get()
    cat = resolve_category(category)
    method = _model(method)
    if method == "straight":
        raise ToolError("invalid_parameters", "service_area is network-based; use method network_distance, walk_constant or walk_terrain.")
    thr = _threshold(threshold, unit, method)
    v = _speed(speed_m_s)
    if not (0 <= simplify_m <= 20):
        raise ToolError("invalid_parameters", "simplify_m must be 0..20 m (display simplification only).")
    area = eng.area(polygon=polygon) if polygon else (eng.area(locality=locality) if locality else None)
    weight = _weight(method)
    Lq = thr if unit == "m" else thr * 60 * v
    net = eng.net(network_version)
    m = net.matrix(cat, eligibility, weight)
    if m is None:
        raise ToolError("no_mapped_facilities", f"No snapped {cat} facilities in the modeled network.")
    lines = _covered_lines(net, m, weight, Lq)
    if area:
        lines = lines.intersection(area["geom"])
    disp = lines.simplify(simplify_m) if simplify_m > 0 else lines
    val, st, _ = origin_values(eng, method, network_version, cat, eligibility, v)
    mask, alabel = _area_mask(eng, area)
    pop = eng.O["pop"].values
    tot = pop[mask].sum()
    cov = pop[mask & (st == "reachable") & (val <= thr)].sum()
    res = {"threshold": thr, "unit": unit, "network_length_km": round(lines.length / 1000, 3),
           "n_line_parts": len(getattr(lines, "geoms", [])),
           "population_area": alabel, "population_total": round(float(tot), 1), "population_covered": round(float(cov), 1),
           "population_covered_pct": round(100 * cov / tot, 2) if tot else None,
           "population_unsnapped": round(float(pop[mask & (st == "unsnapped")].sum()), 1),
           "population_unreachable": round(float(pop[mask & (st == "unreachable_in_modeled_network")].sum()), 1),
           "facilities_used": len(m["facs"]), "facilities_not_snapped": m["unsnapped"],
           "geometry_note": "Actual reachable network lines (partial edges interpolated at the threshold). Not a polygon/isochrone."
           + (f" Display simplified with tolerance {simplify_m} m." if simplify_m else "")}
    feats = [_feat(disp, {"role": "service_area_network_lines", "category": cat, "threshold": thr, "unit": unit})] if include_geometry else []
    return envelope("service_area", {"category": cat, "threshold": thr, "unit": unit, "method": method, "speed_m_s": v,
                                     "eligibility": eligibility, "area": alabel},
                    res, units={"length": "km", "population": "persons (PCBS 2020 projection)", "threshold": unit},
                    model=MODEL_NOTE[method], version=network_version, geojson=_fc(feats) if include_geometry else None,
                    assumptions=[SPEED_NOTE] if unit == "min" else [], warnings=area["warnings"] if area else [],
                    sources=("osm", "pcbs", "ghs", "fabdem") if method == "walk_terrain" else ("osm", "pcbs", "ghs"))


def coverage_gaps(category, threshold, unit="m", method="straight", network_version="inclusive", speed_m_s=None,
                  eligibility="baseline", locality=None, polygon=None, include_geometry=True, max_features=500):
    eng = Engine.get()
    cat = resolve_category(category)
    method = _model(method)
    thr = _threshold(threshold, unit, method)
    v = _speed(speed_m_s)
    area = eng.area(polygon=polygon) if polygon else (eng.area(locality=locality) if locality else None)
    val, st, fac = origin_values(eng, method, network_version, cat, eligibility, v)
    mask, alabel = _area_mask(eng, area)
    O = eng.O
    pop = O["pop"].values
    cls = np.where(st == "unsnapped", "unknown_unsnapped",
                   np.where(st == "reachable", np.where(val <= thr, "covered", "gap_beyond_threshold"), "gap_no_network_path"))
    tot = pop[mask].sum()
    s = {c: float(pop[mask & (cls == c)].sum()) for c in ("covered", "gap_beyond_threshold", "gap_no_network_path", "unknown_unsnapped")}
    gapm = mask & np.isin(cls, ["gap_beyond_threshold", "gap_no_network_path"])
    per = []
    for code in sorted(set(O.loccode[mask])):
        mm = mask & (O.loccode.values == code)
        pt = pop[mm].sum()
        g = pop[mm & gapm].sum()
        per.append({"loccode": code, "locality": O.locality.values[mm][0] if "locality" in O else code,
                    "population": round(float(pt), 1), "gap_population": round(float(g), 1),
                    "gap_pct": round(float(100 * g / pt), 2) if pt else None,
                    "gap_populated_cell_area_dunam": round(float(O.piece_area_m2.values[mm & gapm].sum() / DUNAM_M2), 1)})
    per.sort(key=lambda r: -(r["gap_pct"] or 0))
    feats = []
    if include_geometry:
        idx = np.flatnonzero(gapm)
        idx = idx[np.argsort(-pop[idx])][:int(max_features)]
        for i in idx:
            feats.append(_feat(O.geometry.values[i], {"origin_id": O.origin_id.values[i], "population": round(float(pop[i]), 2),
                                                      "class": cls[i], "value": None if not np.isfinite(val[i]) else round(float(val[i]), 2),
                                                      "unit": unit, "loccode": O.loccode.values[i]}))
    res = {"threshold": thr, "unit": unit, "area": alabel, "population_total": round(float(tot), 1),
           "gap_population": round(s["gap_beyond_threshold"] + s["gap_no_network_path"], 1),
           "gap_pct": round(100 * (s["gap_beyond_threshold"] + s["gap_no_network_path"]) / tot, 2) if tot else None,
           "population_by_class": {k: round(x, 1) for k, x in s.items()},
           "gap_origins": int(gapm.sum()), "origins_in_area": int(mask.sum()),
           "gap_populated_cell_area_dunam": round(float(O.piece_area_m2.values[gapm].sum() / DUNAM_M2), 1),
           "residential_area_dunam": None,
           "residential_area_note": "Not computed: no defensible residential/planning polygon dataset was acquired (GeoMOLG not available). "
                                    "gap_populated_cell_area_dunam is the area of populated GHS-POP grid-cell pieces, NOT residential land.",
           "by_locality": per, "geometry_features_returned": len(feats), "geometry_truncated": bool(gapm.sum() > len(feats)) if include_geometry else None}
    return envelope("coverage_gaps", {"category": cat, "threshold": thr, "unit": unit, "method": method, "speed_m_s": v,
                                      "network_version": network_version if method != "straight" else None, "eligibility": eligibility},
                    res, units={"population": "persons (PCBS 2020 projection)", "area": "dunam (1,000 m²)", "threshold": unit},
                    model=MODEL_NOTE[method], version=network_version if method != "straight" else None,
                    geojson=_fc(feats) if include_geometry else None, warnings=area["warnings"] if area else [],
                    assumptions=["Origins = GHS-POP 2020 grid-cell pieces scaled to PCBS 2020 locality totals; each origin's population is "
                                 "assigned to one representative point."] + ([SPEED_NOTE] if unit == "min" else []),
                    extra_limits=["Refugee-camp populations: grids underestimate camps 4-5x; totals are PCBS, within-camp spread uncertain."])


PCBS_SUPPORTED = ("population", "population_change", "population_growth_pct")


def pcbs_indicator(indicator, locality=None, year=None, year_from=None, year_to=None, polygon=None):
    eng = Engine.get()
    if indicator not in PCBS_SUPPORTED:
        raise ToolError("unsupported_indicator", f"Indicator '{indicator}' is not available. Supported: {PCBS_SUPPORTED}. "
                        "Age structure, households and other 2017-census tables were not acquired.", supported=list(PCBS_SUPPORTED))
    years = [2017, 2018, 2019, 2020, 2021]
    miss = "PCBS locality values exist in the acquired table only for 2017-2021; other years are not extrapolated. " \
           "A newer 2017-2026 PCBS table was not acquired (this does not mean it does not exist)."
    if polygon is not None:
        if indicator != "population" or (year not in (None, 2020)):
            raise ToolError("unsupported_request", "For a polygon only a 2020 grid-based population estimate is available.")
        area = eng.area(polygon=polygon)
        mask, _ = _area_mask(eng, area)
        est = float(eng.O["pop"].values[mask].sum())
        return envelope("pcbs_indicator", {"indicator": "population", "polygon": True, "year": 2020},
                        {"value": round(est, 0), "value_type": "ESTIMATE (not published by PCBS)",
                         "method": "Sum of PCBS 2020 locality totals distributed over GHS-POP 2020 grid-cell pieces whose representative "
                                   "point lies inside the polygon (pieces assigned whole).", "origins_counted": int(mask.sum())},
                        units={"value": "persons"}, warnings=area["warnings"] + ["PCBS does not publish neighbourhood populations."],
                        extra_limits=["Estimate accuracy depends on the grid; camps are underestimated by the grids before scaling."])
    if locality is None:
        raise ToolError("invalid_parameters", "Give a locality (PCBS code or name) or a polygon.")
    q = str(locality)
    digits = "".join(ch for ch in q if ch.isdigit())
    t = eng.pcbs
    row = t[(t.pcbs_code == digits) | (t.loccode == digits)] if digits else t.iloc[0:0]
    if row.empty:
        try:
            r = eng.locality(q)
            row = t[t.loccode == r.LOCCODE]
        except ToolError:
            from .engine import norm_text
            row = t[t.name_en.map(norm_text) == norm_text(q)]
    if row.empty:
        raise ToolError("unknown_locality", f"'{locality}' is not a locality in the PCBS Nablus governorate table. PCBS publishes "
                        "localities, not neighbourhoods; for a neighbourhood use a polygon (grid-based estimate).")
    r = row.iloc[0]

    def val(y):
        if y not in years:
            raise ToolError("year_not_available", f"Year {y} is not in the acquired PCBS table. {miss}", available_years=years)
        return float(r[f"pop_{y}"]), int(r[f"pop_{y}_published"])

    try:
        loc_ar = str(eng.locality(r.name_en).NAMEAR)
    except Exception:
        loc_ar = None
    if indicator == "population":
        y = 2020 if year is None else int(year)
        raw, pub = val(y)
        res = {"locality": r.name_en, "locality_ar": loc_ar, "pcbs_code": r.pcbs_code, "loccode": r.loccode, "year": y, "value": pub,
               "value_unrounded": round(raw, 3), "value_type": "projection (PCBS mid-year, based on 2017 census)"}
    else:
        y0, y1 = int(year_from or 2017), int(year_to or 2021)
        (a, ap), (b, bp) = val(y0), val(y1)
        res = {"locality": r.name_en, "locality_ar": loc_ar, "pcbs_code": r.pcbs_code, "year_from": y0, "year_to": y1,
               "value": (bp - ap) if indicator == "population_change" else round(100 * (b - a) / a, 3),
               "from_value": ap, "to_value": bp, "value_type": "derived from PCBS projections"}
    return envelope("pcbs_indicator", {"indicator": indicator, "locality": locality, "year": year, "year_from": year_from,
                                       "year_to": year_to}, res,
                    units={"value": "persons" if indicator != "population_growth_pct" else "%"},
                    sources=("pcbs",), extra_limits=[miss])


SUMMARY_METRICS = ("facilities_per_10k", "facility_count", "population_2020", "pct_population_within", "median_value", "gap_population")


def summarize_by(metric, category=None, unit_of_analysis="locality", threshold=None, unit="min", method="walk_terrain",
                 network_version="inclusive", speed_m_s=None, eligibility="baseline", ascending=None):
    eng = Engine.get()
    if unit_of_analysis != "locality":
        raise ToolError("unsupported_unit", "Only 'locality' (7 PCBS localities) is available; neighbourhood boundaries were not acquired.")
    if metric not in SUMMARY_METRICS:
        raise ToolError("invalid_parameters", f"metric must be one of {SUMMARY_METRICS}.")
    cats = [resolve_category(category)] if category else list(CATEGORIES)
    pc = eng.pcbs.set_index("loccode")
    rows = []
    vals = None
    if metric in ("pct_population_within", "median_value", "gap_population"):
        if len(cats) != 1:
            raise ToolError("invalid_parameters", f"metric {metric} needs one category.")
        method = _model(method)
        v = _speed(speed_m_s)
        thr = _threshold(threshold, unit, method) if metric != "median_value" else None
        vals, st, _ = origin_values(eng, method, network_version, cats[0], eligibility, v)
    for r in eng.loc.itertuples():
        pop20 = int(pc.loc[r.LOCCODE, "pop_2020_published"])
        rec = {"loccode": r.LOCCODE, "locality": r.NAMEEN, "locality_ar": r.NAMEAR, "pcbs_population_2020": pop20}
        n = int(sum(int((eng.facilities(c, eligibility).loccode == r.LOCCODE).sum()) for c in cats))
        rec["facility_count"] = n
        rec["facilities_per_10k"] = round(n / pop20 * 1e4, 3)
        if vals is not None:
            mm = eng.O.loccode.values == r.LOCCODE
            w = eng.O["pop"].values
            ok = mm & (st == "reachable")
            if metric == "median_value":
                rec["median_value"] = None if not ok.any() else round(float(_wq(vals[ok], w[ok], 0.5)), 2)
            else:
                cov = w[ok & (vals <= thr)].sum()
                rec["pct_population_within"] = round(100 * cov / w[mm].sum(), 2)
                rec["gap_population"] = round(float(w[mm].sum() - cov - w[mm & (st == "unsnapped")].sum()), 1)
        rows.append(rec)
    key = "population_2020" if metric == "population_2020" else metric
    if key == "population_2020":
        key = "pcbs_population_2020"
    asc = ascending if ascending is not None else metric in ("facilities_per_10k", "facility_count", "pct_population_within")
    rows.sort(key=lambda x: (x[key] is None, x[key] if asc else -(x[key] or 0)))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    return envelope("summarize_by", {"metric": metric, "categories": cats, "unit_of_analysis": "locality", "threshold": threshold,
                                     "unit": unit, "method": method if vals is not None else None,
                                     "speed_m_s": v if vals is not None else None, "eligibility": eligibility,
                                     "ascending": asc}, {"ranked": rows, "ranked_by": key},
                    units={"facilities_per_10k": "facilities per 10,000 residents (PCBS 2020)", "population": "persons",
                           "median_value": unit if metric == "median_value" else None},
                    version=network_version if vals is not None and method != "straight" else None,
                    extra_limits=["Facilities are counted inside each locality boundary only; residents also use facilities in "
                                  "neighbouring localities. Facility counts are not capacity."],
                    sources=("osm", "pcbs", "boundaries"))


def _wq(x, w, q):
    o = np.argsort(x)
    c = np.cumsum(w[o]) / w.sum()
    return x[o][np.searchsorted(c, q)]


def list_layers():
    import pyogrio
    from .engine import ACC, MAIN, WT, PCBS_CSV, CROSSWALK
    cat = [
        (MAIN, "localities", "7 PCBS study localities (camps separate)", "PCBS boundaries"),
        (MAIN, "network_extent", "Routing extent (study area + 3 km + 1 km)", "Phase 1"),
        (MAIN, "walk_strict_edges", "Strict walking network (frozen Phase 1)", OSM_SNAPSHOT),
        (MAIN, "walk_inclusive_edges", "Inclusive walking network (frozen Phase 1)", OSM_SNAPSHOT),
        (ACC, "facilities_phase2", "Classified health facilities (baseline + sensitivity eligibility)", OSM_SNAPSHOT),
        (ACC, "population_origins", "Population origins: GHS-POP 2020 pieces scaled to PCBS 2020", POP_REF),
        (ACC, "snap_connectors", "Validated snap positions of origins and facilities", "Phase 2C"),
        (WT, "profile_subsegments", "FABDEM directional profile subsegments (~10 m)", "FABDEM V1-2 + OSM"),
        (WT, "origins_walking_time", "Validated M2/M3 results per origin (reference)", "Phase 2G"),
        (WT, "service_areas_network", "Validated service-area lines (reference)", "Phase 2G"),
    ]
    out = []
    for f, lyr, desc, date in cat:
        info = pyogrio.read_info(f, layer=lyr)
        out.append({"name": lyr, "file": str(f.relative_to(f.parents[2])), "description": desc, "date_or_source": date,
                    "features": int(info["features"]), "geometry": info["geometry_type"], "crs": info["crs"],
                    "fields_sample": [str(x) for x in list(info["fields"])[:12]]})
    for f, desc in ((PCBS_CSV, "PCBS locality projections 2017-2021, all 62 Nablus governorate localities"),
                    (CROSSWALK, "Locality-code crosswalk: GPKG LOCCODE = '11' + PCBS code")):
        out.append({"name": f.name, "file": str(f.relative_to(f.parents[2])), "description": desc, "geometry": None})
    return envelope("list_layers", {}, {"layers": out, "coverage": "7 PCBS localities of Nablus city area; routing extent "
                                        "= study area + 3 km buffer + 1 km margin", "crs_measurement": "EPSG:28191",
                                        "crs_geojson": "EPSG:4326"}, sources=("osm", "pcbs", "ghs", "fabdem", "boundaries"))


# ============================================================================================ result cache (2026-12-15)
_RESULT_CACHE: dict = {}
_RESULT_CACHE_MAX = 64


def cached(_tool, _fn, **kw):
    """Reuse the result of a deterministic read-only tool when ALL inputs are identical (network, speed, threshold,
    method, category, area...). Any changed input gives a different key, so a changed setting is always recomputed."""
    import json as _json
    key = (_tool, _json.dumps(kw, sort_keys=True, default=str))
    eng = Engine.get()
    with eng.lock:
        if key in _RESULT_CACHE:
            hit = _RESULT_CACHE.pop(key)
            _RESULT_CACHE[key] = hit                     # LRU order
            return hit
    out = _fn(**kw)
    with eng.lock:
        _RESULT_CACHE[key] = out
        while len(_RESULT_CACHE) > _RESULT_CACHE_MAX:
            _RESULT_CACHE.pop(next(iter(_RESULT_CACHE)))
    return out


# ============================================================================================ route tools (2026-12-15)
ROUTE_NOTE = ("Route costs are summed along each route's own network arcs: distance = network metres; slope-adjusted time = "
              "directional Tobler (FABDEM) equivalent metres / flat speed; connectors between a location/facility and the "
              "network are straight, flat walking links.")
CLOSURE_NOTE = ("HYPOTHETICAL closure: the selected physical segment is excluded (both directions) only inside this "
                "simulation; the shared walking network is not modified. It is not a reported real closure.")


def _setup_origin(eng, point, network_version):
    p, warns = eng.point(point["lon"], point["lat"])
    net = eng.net(network_version)
    snap = net.snap(p)
    if snap.snap_status != "snapped":
        raise ToolError("unsnapped_location", f"The location is {snap.connector_m:.0f} m from the nearest {network_version} "
                        f"walking edge (threshold {eng.thr_origin:.1f} m); network routes are not computed.",
                        connector_m=round(float(snap.connector_m), 1))
    if int(snap.ambiguous_component):
        warns.append("Snap is ambiguous: an edge of another network component lies within 10 m of the nearest edge.")
    return p, warns, net, snap


def resolve_facility(eng, cat, facility, eligibility="baseline"):
    """fac_id or a name (Arabic/English, generic words ignored) -> one facility row of the category."""
    fac = eng.facilities(cat, eligibility)
    if facility in set(fac.fac_id):
        return fac[fac.fac_id == facility].iloc[0]
    generic = {"مستشفى", "المستشفى", "مشفى", "hospital", "صيدلية", "الصيدلية", "pharmacy", "عيادة", "العيادة", "مركز", "clinic"}
    q = norm_text(facility)
    q_core = " ".join(t for t in q.split() if t not in {norm_text(g) for g in generic})
    hits = []
    for r in fac.itertuples():
        for nm in (r.name_ar, r.name_en):
            if not isinstance(nm, str) or not nm:
                continue
            n = norm_text(nm)
            core = " ".join(t for t in n.split() if t not in {norm_text(g) for g in generic})
            if core and q_core and (core in q_core or q_core in core or n == q):
                hits.append(r)
                break
    if len(hits) == 1:
        return fac[fac.fac_id == hits[0].fac_id].iloc[0]
    opts = [{"fac_id": r.fac_id, "name_ar": _clean(r.name_ar), "name_en": _clean(r.name_en)} for r in (hits or list(fac.itertuples()))]
    if hits:
        raise ToolError("ambiguous_facility", f"'{facility}' matches several {cat} facilities.", matches=opts)
    raise ToolError("unknown_facility", f"'{facility}' is not a mapped {cat} facility (OSM 2026-12-13).", options=opts)


def _path_rec(net, path, v, criterion):
    return {"criterion": criterion, "distance_m": round(path["w_m"], 1), "walk_terrain_min": round(path["eq_m"] / v / 60, 2),
            "walk_constant_min": round(path["w_m"] / v / 60, 2), "n_arcs": len(path["rows"])}


def _path_feats(net, p, snap, path, props):
    return [_feat(g, {**props, "segment": kind, "assumed_connection": kind != "network", "length_m": round(g.length, 1)})
            for kind, g in net.path_pieces(p, snap, path)]


def _nearest_path(net, snap, cat, eligibility, weight):
    tot, info = net.point_costs(snap, cat, eligibility, weight)
    if tot is None or not np.isfinite(tot).any():
        return None, None
    fi = int(np.nanargmin(np.where(np.isfinite(tot), tot, np.nan)))
    return info["m"]["facs"][fi][0], net.matrix_path(snap, info, fi, weight)


def compare_routes(point, category="hospital", facility=None, network_version="inclusive", speed_m_s=None, eligibility="baseline"):
    """Shortest-distance route vs fastest slope-adjusted route to the SAME facility from the same origin."""
    eng = Engine.get()
    cat = resolve_category(category)
    v = _speed(speed_m_s)
    p, warns, net, snap = _setup_origin(eng, point, network_version)
    if facility:
        fid = resolve_facility(eng, cat, facility, eligibility).fac_id
        rule = "facility chosen by the user"
    else:
        fid, _ = _nearest_path(net, snap, cat, eligibility, "eq")
        if fid is None:
            raise ToolError("no_reachable_facility", "No facility of this category is connected to the location in the modeled network.")
        rule = "nearest facility by slope-adjusted walking time (no facility named)"
    out = {}
    for crit, w in (("shortest_distance", "w"), ("fastest_terrain", "eq")):
        tot, info = net.point_costs(snap, cat, eligibility, w)
        ids = [f[0] for f in info["m"]["facs"]]
        if fid not in ids or not np.isfinite(tot[ids.index(fid)]):
            raise ToolError("no_reachable_facility", "The chosen facility is disconnected from the location in the modeled network "
                            "(or not snapped to it).", fac_id=fid)
        out[crit] = net.matrix_path(snap, info, ids.index(fid), w)
    same = out["shortest_distance"]["rows"] == out["fastest_terrain"]["rows"] and out["shortest_distance"]["side"] == out["fastest_terrain"]["side"]
    S, F_ = (_path_rec(net, out[k], v, k) for k in ("shortest_distance", "fastest_terrain"))
    fr = eng.F.set_index("fac_id", drop=False).loc[fid]
    feats = [_feat(p, {"role": "query_location"}), _feat(fr.geometry, {"role": "facility", "rank": 1, **_fac_props(fr)})]
    for k, lab in (("shortest_distance", "shortest"), ("fastest_terrain", "fastest")):
        feats += _path_feats(net, p, snap, out[k], {"role": "route_" + lab, "layer": lab, "criterion": k, "fac_id": fid})
    res = {"destination": {**_fac_props(fr), "straight_distance_m": round(float(fr.geometry.distance(p)), 1)},
           "destination_rule": rule, "routes": [S, F_], "same_path": bool(same),
           "difference": {"distance_m_fastest_minus_shortest": round(F_["distance_m"] - S["distance_m"], 1),
                          "terrain_min_shortest_minus_fastest": round(S["walk_terrain_min"] - F_["walk_terrain_min"], 2)}}
    return envelope("compare_routes", {"point": point, "category": cat, "facility": fid, "speed_m_s": v, "eligibility": eligibility,
                                       "method": "network_distance vs walk_terrain"},
                    res, units={"distance": "m", "time": "min", "speed": "m/s"}, model=ROUTE_NOTE, version=network_version,
                    warnings=warns, geojson=_fc(feats), assumptions=[SPEED_NOTE], sources=("osm", "fabdem"))


def network_segment(point, network_version="inclusive", max_m=30.0):
    """The physical walking segment nearest to a clicked location (to choose a hypothetical closure)."""
    eng = Engine.get()
    p, warns = eng.point(point["lon"], point["lat"])
    net = eng.net(network_version)
    e, d = net.segment_at(p, max_m)
    r = net.E.iloc[e]
    res = {"edge_uid": r.physical_edge_uid, "highway": r.highway, "length_m": round(float(r.length_m), 1),
           "distance_from_click_m": round(d, 1), "component_id": r.component_id}
    return envelope("network_segment", {"point": point, "max_m": max_m}, res, units={"length": "m"}, version=network_version,
                    warnings=warns, geojson=_fc([_feat(r.geometry, {"role": "closed_segment", "layer": "closed_segment", **res})]),
                    sources=("osm",))


def closure_reroute(point, closed_point=None, closed_edge_uid=None, category="hospital", facility=None, method="walk_terrain",
                    network_version="inclusive", speed_m_s=None, eligibility="baseline"):
    """Original route vs alternative route to the SAME facility with one physical segment hypothetically closed."""
    eng = Engine.get()
    cat = resolve_category(category)
    v = _speed(speed_m_s)
    if method not in ("network_distance", "walk_terrain", "walk_constant"):
        raise ToolError("invalid_parameters", "method must be network_distance, walk_constant or walk_terrain.")
    weight = "eq" if method == "walk_terrain" else "w"
    p, warns, net, snap = _setup_origin(eng, point, network_version)
    if closed_edge_uid and closed_edge_uid in set(net.E.physical_edge_uid):
        e = int(np.flatnonzero(net.E.physical_edge_uid.values == closed_edge_uid)[0])
    elif closed_point:
        e, _d = net.segment_at(eng.point(closed_point["lon"], closed_point["lat"])[0])
    else:
        raise ToolError("invalid_parameters", "Give closed_point (clicked location) or closed_edge_uid of the closed segment.")
    seg = net.E.iloc[e]
    fid = resolve_facility(eng, cat, facility, eligibility).fac_id if facility else _nearest_path(net, snap, cat, eligibility, weight)[0]
    if fid is None:
        raise ToolError("no_reachable_facility", "No facility of this category is connected to the location in the modeled network.")
    orig = net.od_path(snap, fid, weight)
    if orig is None:
        raise ToolError("no_reachable_facility", "The facility is disconnected from the location in the modeled network.", fac_id=fid)
    uses = e in net.path_edges(orig, snap) or int(net.fsnap.loc[fid, "edge_idx"]) == e
    scen, alt, snap2, reason = None, None, snap, None
    if int(net.fsnap.loc[fid, "edge_idx"]) == e:
        scen, reason = "destination_cannot_connect", "The facility joins the walking network on the closed segment itself."
    else:
        if int(snap.edge_idx) == e:
            snap2 = net.snap_excluding(p, (e,))
            if snap2.snap_status != "snapped":
                scen, reason = "origin_cannot_connect", (f"The location joins the network on the closed segment and no other walking "
                                                         f"segment is within {eng.thr_origin:.1f} m.")
        if scen is None:
            alt = net.od_path(snap2, fid, weight, closed_edges=(e,))
            if alt is None:
                scen, reason = "no_alternative", "No walking path to the same facility avoids the closed segment in the modeled network."
            else:
                scen = "rerouted" if uses else "unaffected"
    O = _path_rec(net, orig, v, "original")
    fr = eng.F.set_index("fac_id", drop=False).loc[fid]
    feats = [_feat(p, {"role": "query_location"}), _feat(fr.geometry, {"role": "facility", "rank": 1, **_fac_props(fr)}),
             _feat(seg.geometry, {"role": "closed_segment", "layer": "closed_segment", "hypothetical": True,
                                  "edge_uid": seg.physical_edge_uid, "length_m": round(float(seg.length_m), 1)})]
    feats += _path_feats(net, p, snap, orig, {"role": "route_original", "layer": "original", "fac_id": fid})
    res = {"destination": {**_fac_props(fr)}, "closed_segment": {"edge_uid": seg.physical_edge_uid, "highway": seg.highway,
                                                                 "length_m": round(float(seg.length_m), 1), "hypothetical": True},
           "original_uses_closed_segment": bool(uses), "scenario_status": scen, "reason": reason, "original": O,
           "alternative": None, "change": None, "ranked_by": method}
    if alt is not None:
        Al = _path_rec(net, alt, v, "alternative")
        res["alternative"] = Al
        res["change"] = {"distance_m": round(Al["distance_m"] - O["distance_m"], 1),
                         "walk_terrain_min": round(Al["walk_terrain_min"] - O["walk_terrain_min"], 2),
                         "walk_constant_min": round(Al["walk_constant_min"] - O["walk_constant_min"], 2)}
        feats += _path_feats(net, p, snap2, alt, {"role": "route_alternative", "layer": "alternative", "fac_id": fid})
        if snap2 is not snap:
            warns.append("The location was re-snapped to the nearest open segment for the closure scenario.")
    return envelope("closure_reroute", {"point": point, "category": cat, "facility": fid, "method": method, "speed_m_s": v,
                                        "eligibility": eligibility, "closed_edge_uid": seg.physical_edge_uid},
                    res, units={"distance": "m", "time": "min"}, model=ROUTE_NOTE, version=network_version, warnings=warns,
                    geojson=_fc(feats), assumptions=[CLOSURE_NOTE, SPEED_NOTE], sources=("osm", "fabdem"))


def reachable_facilities(point, categories=("primary_care", "pharmacy"), threshold=15, unit="min", method="walk_terrain",
                         network_version="inclusive", speed_m_s=None, eligibility="baseline", max_routes=5, route_fac_id=None):
    """ALL facilities of the categories reachable within the threshold from one origin (before any display limit),
    sorted by walking time/distance, with route distance along each route's own geometry."""
    eng = Engine.get()
    cats = [resolve_category(c) for c in (categories or ("primary_care", "pharmacy"))]
    method = _model(method)
    if method == "straight":
        raise ToolError("invalid_parameters", "reachable_facilities is network-based: use walk_terrain, walk_constant or network_distance.")
    thr = _threshold(threshold, unit, method)
    v = _speed(speed_m_s)
    if not (0 <= int(max_routes) <= 30):
        raise ToolError("invalid_parameters", "max_routes must be 0..30.")
    p, warns, net, snap = _setup_origin(eng, point, network_version)
    weight = _weight(method)
    F = eng.F.set_index("fac_id", drop=False)
    rows, paths = [], {}
    for cat in cats:
        tot, info = net.point_costs(snap, cat, eligibility, weight)
        totw, _iw = net.point_costs(snap, cat, eligibility, "w")
        if tot is None:
            continue
        val = tot if method == "network_distance" else tot / v / 60
        for fi in np.flatnonzero(np.isfinite(val) & (val <= thr)):
            fid = info["m"]["facs"][fi][0]
            path = net.matrix_path(snap, info, fi, weight)
            paths[fid] = path
            pr = _fac_props(F.loc[fid])
            pr.update({"value": round(float(val[fi]), 2), "walk_terrain_min": round(path["eq_m"] / v / 60, 2),
                       "walk_constant_min": round(path["w_m"] / v / 60, 2), "route_distance_m": round(path["w_m"], 1),
                       "network_distance_m": round(float(totw[fi]), 1),
                       "straight_distance_m": round(float(F.geometry[fid].distance(p)), 1)})
            rows.append(pr)
    rows.sort(key=lambda r: (r["value"], r["fac_id"]))
    for i, r in enumerate(rows, 1):
        r["rank"] = i
    feats = [_feat(p, {"role": "query_location"})]
    show = [r["fac_id"] for r in rows if r["fac_id"] == route_fac_id] if route_fac_id else [r["fac_id"] for r in rows[:int(max_routes)]]
    if route_fac_id and not show:
        warns.append(f"Facility {route_fac_id} is not within the threshold; no route drawn.")
    for r in rows:
        feats.append(_feat(F.geometry[r["fac_id"]], {"role": "facility", "rank": r["rank"], "route_drawn": r["fac_id"] in show, **r}))
    for fid in show:
        rk = next(r["rank"] for r in rows if r["fac_id"] == fid)
        feats += _path_feats(net, p, snap, paths[fid], {"role": "route", "rank": rk, "fac_id": fid})
    counts = {c: sum(1 for r in rows if r["category"] == c) for c in cats}
    return envelope("reachable_facilities", {"point": point, "categories": cats, "threshold": thr, "unit": unit, "method": method,
                                             "speed_m_s": v, "eligibility": eligibility, "max_routes": int(max_routes),
                                             "route_fac_id": route_fac_id},
                    {"count_total": len(rows), "count_by_category": counts, "routes_drawn": show, "ranked_by": method,
                     "facilities": rows},
                    status="ok" if rows else "no_results", units={"distance": "m", "time": "min"}, model=MODEL_NOTE[method] + " " + ROUTE_NOTE,
                    version=network_version, warnings=warns + ([] if rows else ["No facility of these categories within the threshold."]),
                    geojson=_fc(feats), assumptions=[SPEED_NOTE] if unit == "min" else [], sources=("osm", "fabdem"))


def compare_straight_network(point, category="hospital", network_version="inclusive", speed_m_s=None, eligibility="baseline"):
    """Nearest facility by straight-line distance vs by walking-network distance; both distances for EACH facility (same
    destination), and the nearest facility actually connected in the modeled network."""
    eng = Engine.get()
    cat = resolve_category(category)
    v = _speed(speed_m_s)
    p, warns, net, snap = _setup_origin(eng, point, network_version)
    fac = eng.facilities(cat, eligibility).set_index("fac_id", drop=False)
    totw, infow = net.point_costs(snap, cat, eligibility, "w")
    tote, _ie = net.point_costs(snap, cat, eligibility, "eq")
    ids = [f[0] for f in infow["m"]["facs"]] if infow else []
    rows = []
    for fid, r in fac.iterrows():
        sd = float(r.geometry.distance(p))
        nd = float(totw[ids.index(fid)]) if fid in ids and np.isfinite(totw[ids.index(fid)]) else None
        te = float(tote[ids.index(fid)]) if fid in ids and np.isfinite(tote[ids.index(fid)]) else None
        pr = _fac_props(r)
        pr.update({"straight_distance_m": round(sd, 1), "network_distance_m": None if nd is None else round(nd, 1),
                   "difference_m": None if nd is None else round(nd - sd, 1),
                   "detour_ratio": None if nd is None or sd <= 0 else round(nd / sd, 2),
                   "walk_terrain_min": None if te is None else round(te / v / 60, 2),
                   "network_status": "reachable" if nd is not None else ("facility_not_snapped" if fid not in ids else "unreachable_in_modeled_network")})
        rows.append(pr)
    by_s = min(rows, key=lambda x: x["straight_distance_m"])
    reach = [x for x in rows if x["network_distance_m"] is not None]
    by_n = min(reach, key=lambda x: x["network_distance_m"]) if reach else None
    rows.sort(key=lambda x: (x["network_distance_m"] is None, x["network_distance_m"] or 0, x["straight_distance_m"]))
    feats = [_feat(p, {"role": "query_location"})]
    for x, lab in ((by_n, "network"), (by_s, "straight")):
        if x is None:
            continue
        feats.append(_feat(fac.geometry[x["fac_id"]], {"role": "facility", "rank": 1 if lab == "network" else 2,
                                                       "nearest_by": lab, "layer": lab, **x}))
        feats.append(_feat(shapely.LineString([p, fac.geometry[x["fac_id"]]]), {"role": "straight_line", "layer": "straight",
                                                                               "fac_id": x["fac_id"], "length_m": x["straight_distance_m"]}))
        if x["network_distance_m"] is not None:
            fi = ids.index(x["fac_id"])
            path = net.matrix_path(snap, infow, fi, "w")
            feats += _path_feats(net, p, snap, path, {"role": "route", "layer": "network", "rank": 1 if lab == "network" else 2,
                                                      "fac_id": x["fac_id"]})
        if by_n is not None and by_n["fac_id"] == by_s["fac_id"]:
            break
    res = {"nearest_by_straight": by_s, "nearest_by_network": by_n, "same_facility": bool(by_n and by_n["fac_id"] == by_s["fac_id"]),
           "straight_nearest_connected": by_s["network_distance_m"] is not None, "facilities": rows}
    return envelope("compare_straight_network", {"point": point, "category": cat, "speed_m_s": v, "eligibility": eligibility,
                                                 "method": "straight vs network_distance"},
                    res, status="ok" if by_n else "no_reachable_facility", units={"distance": "m", "time": "min"},
                    model=MODEL_NOTE["straight"] + " " + MODEL_NOTE["network_distance"], version=network_version, warnings=warns,
                    geojson=_fc(feats), assumptions=[SPEED_NOTE], sources=("osm", "fabdem"))


# ============================================================================ natural-language locations (2026-12-15)
LOCATION_NOTE = ("Locations are resolved deterministically from the offline place index (no language model, no online geocoder). "
                 "Streets, neighbourhoods, campuses and localities are extended features: their point is a representative point "
                 "(approximate=true) and long streets / large areas are not used as an origin without a landmark or intersection.")


def _place_feature(rec, role):
    if not rec or rec.get("lon") is None:
        return None
    p = to28(shapely.Point(rec["lon"], rec["lat"]))
    return _feat(p, {"role": role, "name_ar": rec.get("name_ar"), "name_en": rec.get("name_en"), "kind": rec.get("kind"),
                     "approximate": rec.get("approximate"), "place_id": rec.get("place_id"), "source": rec.get("source")})


def _describe(rec):
    """Nearest named street (Inclusive network edges) and locality of a resolved point - for 'where is X?'."""
    from .places import PlaceIndex
    eng = Engine.get()
    p = to28(shapely.Point(rec["lon"], rec["lat"]))
    ix = PlaceIndex.get()
    best = None
    for pid, g in ix.lines.items():
        d = g.distance(p)
        if d <= 120 and (best is None or d < best[0]):
            best = (d, pid)
    loc = [r.NAMEAR for r in eng.loc.itertuples() if r.geometry.contains(p)]
    out = {"locality_ar": " ".join(str(loc[0]).replace("(", " ").replace(")", " ").split()) if loc else None,
           "in_study_area": bool(eng.study.contains(p)), "in_coverage": bool(eng.extent.contains(p))}
    if best:
        r = ix.rec(ix.by_id[best[1]])
        out.update(nearest_street_ar=r.get("name_ar") or r.get("name_en"), nearest_street_m=round(best[0], 1))
    return out


def resolve_location(question: str | None = None, name: str | None = None, near_street: str | None = None,
                     forced_origin: dict | None = None):
    """Resolve place names. question: find origin / destination / 'where is' target in a whole question. name: one place."""
    from . import places as PL
    if not (question or name):
        raise ToolError("invalid_parameters", "Give a question or a place name.")
    if name:
        r = PL.resolve_name(name, near_street=near_street)
        res = {"mode": "name", "resolution": r}
        recs = [("place", r.get("place") if r.get("status") == "resolved" else None)]
    else:
        q = PL.parse_question(question, forced={"origin": forced_origin} if forced_origin else None)
        res = {"mode": "question", **{k: q[k] for k in ("origin", "destination", "target", "origin_kind", "residual", "cues",
                                                       "wants_route", "wants_nearest")}}
        # markers only for places that were actually accepted (a long street / ambiguous name is not drawn as a start point)
        recs = [(k, (q[k] or {}).get("place") if (q[k] or {}).get("status") == "resolved" else None)
                for k in ("origin", "destination", "target")]
    for role, rec in recs:
        if rec and rec.get("status") is None and role in ("target", "place") and rec.get("lon") is not None:
            rec.update(_describe(rec))
    feats = [f for f in (_place_feature(rec, "resolved_" + role) for role, rec in recs) if f]
    return envelope("resolve_location", {"question": question, "name": name, "near_street": near_street}, res,
                    model=LOCATION_NOTE, warnings=[], geojson=_fc(feats), sources=("places",))


def route_to_facility(point, facility, category=None, method="walk_terrain", network_version="inclusive", speed_m_s=None,
                      eligibility="baseline", origin_label=None):
    """Walking route from a point to ONE named facility (fac_id or name) with the existing network matrices: the same paths
    and costs that nearest_facility reports for that facility."""
    eng = Engine.get()
    v = _speed(speed_m_s)
    if method not in ("walk_terrain", "network_distance", "walk_constant"):
        raise ToolError("invalid_parameters", "method must be walk_terrain, network_distance or walk_constant for a route.")
    p, warns, net, snap = _setup_origin(eng, point, network_version)
    F = eng.F.set_index("fac_id", drop=False)
    if facility in F.index:
        fr = F.loc[facility]
        cat = fr.category
        if cat not in ("hospital", "primary_care", "pharmacy") or (eligibility == "baseline" and int(fr.eligible_baseline) != 1):
            raise ToolError("unknown_facility", f"'{facility}' is not one of the site's facilities (hospital / primary care / pharmacy).")
    else:
        from . import places as PL
        cat = resolve_category(category) if category else None
        rr = PL.resolve_name(facility)
        if rr.get("status") == "resolved" and (rr["place"].get("fac_id") in F.index) and (cat is None or rr["place"]["category"] == cat):
            return route_to_facility(point, rr["place"]["fac_id"], None, method, network_version, speed_m_s, eligibility, origin_label)
        cands = [c for c in (["hospital", "primary_care", "pharmacy"] if cat is None else [cat])]
        hits, last_err = [], None
        for c in cands:
            try:
                hits.append(resolve_facility(eng, c, facility, eligibility))
            except ToolError as e:
                last_err = e
        if len(hits) != 1:
            if hits:
                raise ToolError("ambiguous_facility", f"'{facility}' matches several facilities.",
                                matches=[{"fac_id": h.fac_id, "name_ar": _clean(h.name_ar), "category": h.category} for h in hits])
            raise last_err
        fr, cat = hits[0], hits[0].category
    fid = fr.fac_id
    weight = _weight(method)
    tot, info = net.point_costs(snap, cat, eligibility, weight)
    ids = [f[0] for f in info["m"]["facs"]] if info else []
    if fid not in ids or not np.isfinite(tot[ids.index(fid)]):
        raise ToolError("no_reachable_facility", "The facility is disconnected from the location in the modeled network "
                        "(or not snapped to it); no walking route is computed.", fac_id=fid)
    path = net.matrix_path(snap, info, ids.index(fid), weight)
    rec = _path_rec(net, path, v, "fastest_terrain" if weight == "eq" else "shortest_distance")
    feats = [_feat(p, {"role": "query_location", "label": origin_label}),
             _feat(fr.geometry, {"role": "facility", "rank": 1, **_fac_props(fr)})]
    feats += _path_feats(net, p, snap, path, {"role": "route", "rank": 1, "criterion": rec["criterion"], "fac_id": fid,
                                              "method": method})
    res = {"destination": {**_fac_props(fr), "straight_distance_m": round(float(fr.geometry.distance(p)), 1)},
           "route": rec, "origin_label": origin_label, "origin_snap": {"connector_m": round(float(snap.connector_m), 1)}}
    return envelope("route_to_facility", {"point": point, "facility": fid, "category": cat, "method": method,
                                          "speed_m_s": v, "eligibility": eligibility},
                    res, units={"distance": "m", "time": "min", "speed": "m/s"}, model=ROUTE_NOTE, version=network_version,
                    warnings=warns, geojson=_fc(feats), assumptions=[SPEED_NOTE], sources=("osm", "fabdem"))
