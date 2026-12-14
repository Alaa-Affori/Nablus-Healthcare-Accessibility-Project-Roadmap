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
                     SPEED_MIN, V_PRIMARY, Engine, ToolError, gj, resolve_category)

SOURCES = {
    "osm": {"name": "OpenStreetMap contributors (ODbL)", "date": "2026-12-13", "use": "walking networks, health facilities"},
    "pcbs": {"name": "PCBS – Projected Mid-Year Population for Nablus Governorate by Locality 2017-2021",
             "url": "https://www.pcbs.gov.ps/Portals/_Rainbow/Documents/Nablus.xlsx", "retrieved": "2026-12-13",
             "type": "projection (based on the 2017 census)"},
    "ghs": {"name": "GHS-POP R2023A epoch 2020 (European Commission JRC)", "use": "distribution of PCBS 2020 totals inside localities"},
    "fabdem": {"name": "FABDEM V1-2 (University of Bristol)", "use": "directional slope (Tobler) for walk_terrain"},
    "boundaries": {"name": "PCBS locality polygons (project GeoPackage)", "crs": "EPSG:28191"},
    "moh_docs": {"name": "Ministry of Health (Palestine): Annual Health Report 2021; National Health Strategy 2021-2025",
                 "retrieved": "2026-12-14", "use": "document passages (RAG)"},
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

    if indicator == "population":
        y = 2020 if year is None else int(year)
        raw, pub = val(y)
        res = {"locality": r.name_en, "pcbs_code": r.pcbs_code, "loccode": r.loccode, "year": y, "value": pub,
               "value_unrounded": round(raw, 3), "value_type": "projection (PCBS mid-year, based on 2017 census)"}
    else:
        y0, y1 = int(year_from or 2017), int(year_to or 2021)
        (a, ap), (b, bp) = val(y0), val(y1)
        res = {"locality": r.name_en, "pcbs_code": r.pcbs_code, "year_from": y0, "year_to": y1,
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
                                     "unit": unit, "method": method if vals is not None else None, "eligibility": eligibility,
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
