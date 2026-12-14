"""
Phase 2 - Steps 2B (data audit + selection), 2C (origins, facilities, edge-based snapping), 2D (baseline M0/M1).

Inputs (read-only): Step 2A raw datasets, frozen Phase 1 networks (main GeoPackage layers walk_*_edges, identical to
the frozen GraphML - validated V19 in Phase 1), Step 4 health_facilities, Step 2A inspection GeoPackage.
Outputs (staging -> commit, never overwrites):
  data/processed/phase2/nablus_accessibility.gpkg
  data/processed/qa/step2bcd_qa.json, step2bcd_validation.csv, step2bcd_manifest.json
No walking speeds, times, slope/stair/barrier/checkpoint/settlement penalties. Distances only (EPSG:28191 metres).
Run: .venv\\Scripts\\python.exe analysis\\08_phase2_baseline_access.py
"""
import hashlib
import importlib.util
import json
import os
import random
import re
import shutil
import subprocess
import sys
import time
from collections import defaultdict
from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
import pyogrio
import shapely
from pyproj.transformer import TransformerGroup
from scipy import sparse
from scipy.sparse.csgraph import dijkstra
from scipy.spatial import cKDTree
from shapely.ops import substring

P = Path(__file__).resolve().parents[1]
GPKG = P / "data/processed/nablus_health.gpkg"
INSPECT = P / "data/processed/phase2/phase2a_inspection.gpkg"
OUT_DIR = P / "data/processed/phase2"
OUT_GPKG = OUT_DIR / "nablus_accessibility.gpkg"
QA = P / "data/processed/qa"
OSGEO_PY = Path(r"C:\Users\hp\AppData\Local\Programs\OSGeo4W\bin\python-qgis-ltr.bat")
PCBS_HTML = P / "data/raw/population/pcbs/2026-12-13/NablusE.html"
VERSIONS = ("strict", "inclusive")
CATS = ("hospital", "primary_care", "pharmacy", "dentist")
BANDS_M = (500, 1000, 2000, 3000, 5000)       # descriptive DISTANCE bands (no speed is assumed)
DELTA_M = 10.0      # positional-ambiguity tolerance (OSM positional error of several metres, Haklay 2010) - documented assumption
SUBSTANTIAL_M = 500.0
EPS = 1e-6


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load_b06():
    spec = importlib.util.spec_from_file_location("b06", P / "analysis/06_build_walk_networks.py")
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


def transformer(src, dst):
    return [t for t in TransformerGroup(src, dst, always_xy=True).transformers if "Palestine 1923 to WGS 84 (1)" in t.description][0]


T4326_28 = transformer("EPSG:4326", "EPSG:28191")


def wquant(values, weights, q):
    v, w = np.asarray(values, float), np.asarray(weights, float)
    m = np.isfinite(v) & (w > 0)
    v, w = v[m], w[m]
    if not len(v):
        return np.nan
    o = np.argsort(v)
    v, w = v[o], w[o]
    c = np.cumsum(w) / w.sum()
    return float(v[np.searchsorted(c, q)])


# =====================================================================================================
# 2B - population
# =====================================================================================================
def pcbs_table():
    """Parse the official PCBS table (HTML version of Nablus.xlsx; identical content) for the 7 study localities."""
    t = PCBS_HTML.read_bytes().decode("utf-8", errors="replace")
    txt = re.sub(r"<[^>]+>", " ", t)
    txt = re.sub(r"&nbsp;|&#160;", " ", txt)
    txt = re.sub(r"\s+", " ", txt)
    out = {}
    for code6 in ("150835", "150875", "150880", "150920", "150930", "150931", "150960"):
        m = re.search(code6 + r" ((?:[\d,]+ ){5})", txt + " ")
        if not m:
            sys.exit(f"STOP: PCBS code {code6} not found")
        vals = [int(v.replace(",", "")) for v in m.group(1).split()]
        out["11" + code6] = dict(zip(range(2017, 2022), vals))
    return out


def cell_pieces(npz, key, loc):
    a = npz[key]
    gt = npz[key + "_gt"]
    nd = float(npz[key + "_nodata"][0])
    ny_, nx_ = a.shape
    vals = np.where(np.isfinite(a) & ((a != nd) if np.isfinite(nd) else True), a, 0.0)
    if (vals < 0).any():
        sys.exit(f"STOP: negative population values in {key}")
    r, c = np.meshgrid(np.arange(ny_), np.arange(nx_), indexing="ij")
    lon0 = gt[0] + c * gt[1]
    lat0 = gt[3] + r * gt[5]
    corners = [(lon0, lat0), (lon0 + gt[1], lat0), (lon0 + gt[1], lat0 + gt[5]), (lon0, lat0 + gt[5])]
    xy = [T4326_28.transform(lo.ravel(), la.ravel()) for lo, la in corners]
    ring = np.stack([np.stack([xy[k][0], xy[k][1]], axis=1) for k in (0, 1, 2, 3, 0)], axis=1)
    cells = shapely.polygons(ring)
    cell_area = shapely.area(cells)
    tree = shapely.STRtree(cells)
    rows = []
    for _, L in loc.iterrows():
        idx = tree.query(L.geometry, predicate="intersects")
        inter = shapely.intersection(cells[idx], L.geometry)
        ia = shapely.area(inter)
        for i, g, ar in zip(idx, inter, ia):
            if ar <= 0:
                continue
            frac = ar / cell_area[i]
            rows.append({"cell_id": f"{key}:r{r.ravel()[i]}c{c.ravel()[i]}", "loccode": L.LOCCODE, "cell_value": vals.ravel()[i],
                         "cell_area_m2": cell_area[i], "piece_area_m2": ar, "cell_fraction": frac,
                         "pop_raw": vals.ravel()[i] * frac, "geometry": g})
    return gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:28191")


def population(loc, npz, pcbs):
    comp, pieces = [], {}
    for key in ("worldpop_2017", "worldpop_2020", "worldpop_2025", "worldpop_2026", "ghs_2020", "ghs_2025"):
        pc = cell_pieces(npz, key, loc)
        pieces[key] = pc
        s = pc.groupby("loccode").pop_raw.sum()
        yr = int(key[-4:])
        for code in loc.LOCCODE:
            ref = pcbs[code].get(yr)
            comp.append({"loccode": code, "dataset": key.split("_")[0], "year": yr, "grid_sum_area_weighted": float(s.get(code, 0.0)),
                         "pcbs_same_year": ref, "ratio_grid_to_pcbs": (float(s.get(code, 0.0)) / ref) if ref else None,
                         "cells_touching": int((pc.loccode == code).sum())})
    comp = pd.DataFrame(comp)
    # selection: among grids for 2020 (latest year with official PCBS locality figures and both grids),
    # the one whose locality totals are closest to PCBS 2020 (population-weighted absolute % error)
    score = {}
    for ds in ("worldpop", "ghs"):
        c = comp[(comp.dataset == ds) & (comp.year == 2020)]
        score[ds] = float((abs(c.grid_sum_area_weighted - c.pcbs_same_year)).sum() / c.pcbs_same_year.sum())
    primary = min(score, key=score.get)
    alt = "ghs" if primary == "worldpop" else "worldpop"
    origins = {}
    for role, ds in (("primary", primary), ("alternative", alt)):
        pc = pieces[f"{ds}_2020"].copy()
        tot = pc.groupby("loccode").pop_raw.transform("sum")
        missing = [c for c in loc.LOCCODE if pc[pc.loccode == c].pop_raw.sum() <= 0]
        if missing:
            sys.exit(f"STOP: {ds} 2020 has no population in localities {missing}; cannot distribute PCBS totals")
        pc["pcbs_2020_locality_total"] = pc.loccode.map(lambda c: pcbs[c][2020])
        pc["pop"] = pc.pop_raw / tot * pc.pcbs_2020_locality_total
        pc = pc[pc["pop"] > 0].copy()
        rp = shapely.point_on_surface(pc.geometry.values)
        cen = shapely.centroid(pc.geometry.values)
        inside = shapely.contains(pc.geometry.values, cen)
        pc["geometry"] = np.where(inside, cen, rp)
        pc["point_method"] = np.where(inside, "piece_centroid", "piece_point_on_surface")
        pc["origin_id"] = [f"{role[0].upper()}{i + 1:05d}" for i in range(len(pc))]
        pc["dataset"] = f"{ds}_2020_scaled_to_PCBS_2020"
        origins[role] = gpd.GeoDataFrame(pc, geometry="geometry", crs="EPSG:28191")
    return comp, score, primary, alt, origins


# =====================================================================================================
# 2B/2C - facilities
# =====================================================================================================
AR = re.compile(r"[\u0600-\u06FF]")


def txt(x):
    return x if isinstance(x, str) else None
LAT = re.compile(r"[A-Za-z]")


def facilities():
    hf = pyogrio.read_dataframe(GPKG, layer="health_facilities")
    mc = pyogrio.read_dataframe(INSPECT, layer="osm_health_margin_candidates")
    settle = pyogrio.read_dataframe(GPKG, layer="context_settlements").geometry.union_all()
    rows = []
    for r in hf.itertuples():
        t = json.loads(r.tags_json)
        rows.append({"fac_id": r.fac_id, "name_ar": r.name_ar, "name_en": r.name_en, "type": r.type, "operator": r.operator,
                     "source": r.source, "osm_date": r.osm_date, "osm_type": r.osm_type, "osm_id": r.osm_id,
                     "osm_snapshot_origin": "Step 4 (2026-12-13T10:40:48Z)", "zone": r.location_zone,
                     "dup_group": txt(r.dup_group), "dup_status": r.dup_status, "hospital_verification": txt(r.hospital_verification),
                     "verification_reason": txt(r.hospital_verification_reason), "review_note": txt(r.review_note),
                     "settlement_flag": int(r.settlement_flag), "tags": t, "osm_timestamp": r.osm_timestamp, "geometry": r.geometry})
    for r in mc.itertuples():
        t = json.loads(r.tags_json)
        name = t.get("name", "")
        typ = t.get("amenity") if t.get("amenity") in ("hospital", "clinic", "doctors", "dentist", "pharmacy") else \
            (t.get("healthcare") or "")
        note = []
        if "إسعاف" in name or "ambulance" in name.lower():
            note.append("name suggests ambulance")
        if "الهلال الأحمر" in name:
            note.append("name suggests red_crescent")
        rows.append({"fac_id": f"{r.osm_type[0].upper()}{r.osm_id}", "name_ar": t.get("name:ar") or (name if AR.search(name) and not LAT.search(name) else None),
                     "name_en": t.get("name:en") or (name if LAT.search(name) and not AR.search(name) else None), "type": typ,
                     "operator": t.get("operator"), "source": "OpenStreetMap (ODbL)", "osm_date": (r.osm_timestamp or "")[:10],
                     "osm_type": r.osm_type, "osm_id": r.osm_id, "osm_snapshot_origin": "Step 2A (2026-12-13T15:42:20Z)",
                     "zone": "margin_1km", "dup_group": None, "dup_status": "none", "hospital_verification": None,
                     "verification_reason": None, "review_note": "; ".join(note) or None,
                     "settlement_flag": int(settle.contains(r.geometry)), "tags": t, "osm_timestamp": r.osm_timestamp,
                     "geometry": r.geometry})
    F = gpd.GeoDataFrame(rows, geometry="geometry", crs="EPSG:28191")
    if F.fac_id.duplicated().any():
        sys.exit("STOP: duplicate fac_id between Step 4 and margin candidates")
    tagged = {"hospital": "hospital", "clinic": "primary_care", "doctors": "primary_care", "centre": "primary_care",
              "pharmacy": "pharmacy", "dentist": "dentist"}
    out = []
    for r in F.itertuples():
        tag_cat = tagged.get(r.type, "other")
        reason, cat, base = [], tag_cat, int(tag_cat in CATS)
        vr = ";".join(x for x in (r.verification_reason, r.review_note) if isinstance(x, str))
        if tag_cat == "hospital" and r.hospital_verification == "unverified":
            if "health_centre" in vr:
                cat, reason = "primary_care", ["reclassified hospital->primary care: name = health centre/dispensary (Step 4 evidence)"]
            elif "elderly_home" in vr:
                cat, base, reason = "elderly_home", 0, ["elderly home (excluded category, Step 4 policy)"]
            elif "administration" in vr:
                cat, base, reason = "administration", 0, ["health administration office, not a care facility"]
            elif "ambulance" in vr or "red_crescent" in vr:
                cat, base, reason = "emergency_ambulance", 0, ["ambulance / Red Crescent emergency service, not a hospital"]
            elif "physiotherapy" in vr:
                cat, base, reason = "rehabilitation", 0, ["physiotherapy/rehabilitation centre, not a general hospital"]
            elif "unnamed" in vr:
                cat, base, reason = "unverified_hospital", 0, ["unnamed hospital polygon co-located with Red Crescent/ambulance points (D001)"]
        elif tag_cat == "primary_care" and "ambulance" in vr:
            cat, base, reason = "emergency_ambulance", 0, ["name = ambulance centre (tagged clinic)"]
        elif tag_cat == "primary_care" and "elderly_home" in vr:
            cat, base, reason = "elderly_home", 0, ["elderly home"]
        elif tag_cat == "other":
            reason = [f"healthcare type '{r.type}' is outside the four study categories"]
        ops = "unknown (OSM records existence, not operation)"
        if any(k.split(":")[0] in ("disused", "abandoned", "was", "demolished") for k in r.tags):
            ops, base = "lifecycle tag present (disused/abandoned)", 0
            reason.append("lifecycle tag")
        out.append({"category_tagged": tag_cat, "category": cat, "eligible_baseline": base,
                    "eligible_sensitivity": int(tag_cat in CATS), "operational_status": ops,
                    "eligibility_reason": "; ".join(reason) or ("eligible: tagged category" if base else "")})
    F = pd.concat([F.drop(columns=["tags"]), pd.DataFrame(out, index=F.index)], axis=1)
    F["exists_in_osm"] = 1
    F["dup_representative"] = 1
    # duplicates: high/medium groups = one facility in the baseline (representative = most recent OSM edit, then fac_id)
    for g, grp in F[F.dup_status.isin(["possible_duplicate_high", "possible_duplicate_medium"])].groupby("dup_group"):
        keep = grp.sort_values(["osm_timestamp", "fac_id"], ascending=[False, True]).index[0]
        for i in grp.index:
            if i != keep:
                F.loc[i, "dup_representative"] = 0
                F.loc[i, "eligible_baseline"] = 0
                F.loc[i, "eligibility_reason"] = (F.loc[i, "eligibility_reason"] + "; " if F.loc[i, "eligibility_reason"] else "") + \
                    f"duplicate of {F.loc[keep, 'fac_id']} ({g}, {F.loc[i, 'dup_status']})"
    F["baseline_category"] = np.where(F.eligible_baseline == 1, F.category, "")
    F["sensitivity_category"] = np.where(F.eligible_sensitivity == 1, F.category_tagged, "")
    return gpd.GeoDataFrame(F, geometry="geometry", crs="EPSG:28191")


# =====================================================================================================
# 2C - snapping
# =====================================================================================================
def load_edges(ver):
    E = pyogrio.read_dataframe(GPKG, layer=f"walk_{ver}_edges", columns=["physical_edge_uid", "u", "v", "length_m", "bridge",
                                                                         "tunnel", "layer", "component_id", "comp_type", "highway"])
    E["is_grade_separated"] = ((~E.bridge.fillna("").isin(["", "no"])) | (~E.tunnel.fillna("").isin(["", "no"]))).astype(int)
    E = E.reset_index(drop=True)
    return E


def nearest_candidates(E, tree, pts):
    """For each point: nearest edge distance and all edges within d_min + DELTA_M."""
    d_all = []
    idx_near, dist_near = tree.query_nearest(pts, return_distance=True, all_matches=False)
    dmin = np.full(len(pts), np.inf)
    dmin[idx_near[0]] = dist_near
    res = []
    for i, p in enumerate(pts):
        cand = tree.query(p.buffer(dmin[i] + DELTA_M))
        dd = shapely.distance(E.geometry.values[cand], p)
        keep = dd <= dmin[i] + DELTA_M + EPS
        res.append(sorted(zip(dd[keep], cand[keep])))
    return dmin, res


def snap_points(ver, E, tree, pts, ids, kind, threshold):
    dmin, cands = nearest_candidates(E, tree, pts)
    rows = []
    for i, (pid, p) in enumerate(zip(ids, pts)):
        c = cands[i]
        d0, e0 = c[0]
        chosen, rule = e0, "nearest"
        if E.is_grade_separated[e0]:
            ground = [(d, e) for d, e in c if not E.is_grade_separated[e] and d <= d0 + DELTA_M]
            if ground:
                chosen, rule = ground[0][1], "ground_level_preferred_over_bridge_tunnel"
        dch = float(shapely.distance(E.geometry[chosen], p))
        comps = {E.component_id[e] for _, e in c}
        ambiguous = int(len(comps) > 1)
        alt_largest = min([d for d, e in c if E.comp_type[e] == "largest"], default=np.nan)
        g = E.geometry[chosen]
        off = float(g.project(p))
        sp = g.interpolate(off)
        status = "snapped" if dch <= threshold else "unsnapped_beyond_threshold"
        rows.append({"version": ver, "kind": kind, "point_id": pid, "snap_status": status, "edge_idx": int(chosen),
                     "physical_edge_uid": E.physical_edge_uid[chosen], "component_id": E.component_id[chosen],
                     "comp_type": E.comp_type[chosen], "offset_m": off, "edge_length_m": float(E.length_m[chosen]),
                     "connector_m": dch, "snap_x": sp.x, "snap_y": sp.y, "selection_rule": rule,
                     "ambiguous_component": ambiguous, "n_candidates_within_delta": len(c),
                     "dist_to_largest_component_edge_m": alt_largest, "threshold_m": threshold})
    return pd.DataFrame(rows)


def build_routing(ver, E, snaps):
    """Split snapped edges at virtual nodes (copy only); return csr matrix + lookups. Phase 1 data are not modified."""
    nodes = pd.unique(pd.concat([E.u, E.v]).astype(np.int64))
    nid = {int(n): i for i, n in enumerate(nodes)}
    n_next = len(nodes)
    vnode_rows, arcs, split_check = [], [], []
    point_node = {}
    s_ok = snaps[snaps.snap_status == "snapped"]
    by_edge = defaultdict(list)
    for r in s_ok.itertuples():
        by_edge[r.edge_idx].append(r)
    for ei, er in enumerate(E.itertuples()):
        u, v, L, g = nid[int(er.u)], nid[int(er.v)], float(er.length_m), er.geometry
        gl = g.length
        if ei not in by_edge:
            arcs.append((u, v, L, ei, 0, 0.0, gl)); arcs.append((v, u, L, ei, 0, 0.0, gl))
            continue
        pos_node = {}
        for r in by_edge[ei]:
            o = min(max(r.offset_m, 0.0), gl)
            if o <= EPS:
                point_node[(r.kind, r.point_id)] = u
            elif o >= gl - EPS:
                point_node[(r.kind, r.point_id)] = v
            else:
                key = round(o, 6)
                if key not in pos_node:
                    pos_node[key] = n_next
                    sp = g.interpolate(key)
                    vnode_rows.append({"version": ver, "vnode_index": n_next, "vnode_id": f"V:{ver}:{er.physical_edge_uid}@{key:.3f}",
                                       "physical_edge_uid": er.physical_edge_uid, "offset_m": key, "component_id": er.component_id,
                                       "geometry": shapely.Point(sp.x, sp.y)})
                    n_next += 1
                point_node[(r.kind, r.point_id)] = pos_node[key]
        cuts = sorted(pos_node)
        seq_pos = [0.0] + cuts + [gl]
        seq_node = [u] + [pos_node[k] for k in cuts] + [v]
        parts = []
        for k in range(len(seq_pos) - 1):
            pl = (seq_pos[k + 1] - seq_pos[k]) / gl * L        # exact conservation of the Phase 1 length_m
            parts.append(pl)
            arcs.append((seq_node[k], seq_node[k + 1], pl, ei, k + 1, seq_pos[k], seq_pos[k + 1]))
            arcs.append((seq_node[k + 1], seq_node[k], pl, ei, k + 1, seq_pos[k], seq_pos[k + 1]))
        split_check.append(abs(sum(parts) - L))
    A = pd.DataFrame(arcs, columns=["a", "b", "w", "edge_idx", "part", "s0", "s1"])
    return {"nid": nid, "n": n_next, "arcs": A, "point_node": point_node,
            "vnodes": gpd.GeoDataFrame(vnode_rows, geometry="geometry", crs="EPSG:28191") if vnode_rows else None,
            "split_max_err": max(split_check) if split_check else 0.0, "n_split_edges": len(split_check)}


def route_category(R, F_ok, snaps_f):
    """Multi-source Dijkstra from all facilities of one category (via per-facility leaf nodes + super source)."""
    n0 = R["n"]
    fac_nodes, extra = {}, []
    for k, (fid, conn) in enumerate(F_ok):
        fn = n0 + k
        fac_nodes[fn] = fid
        sn = R["point_node"][("facility", fid)]
        extra += [(fn, sn, conn), (sn, fn, conn)]
    S = n0 + len(F_ok)
    extra += [(S, fn, 0.0) for fn in fac_nodes]
    A = R["arcs"][["a", "b", "w"]]
    allarcs = pd.concat([A, pd.DataFrame(extra, columns=["a", "b", "w"])], ignore_index=True)
    allarcs = allarcs.groupby(["a", "b"], as_index=False).w.min()        # parallel edges -> shortest (no summing)
    N = S + 1
    M = sparse.csr_matrix((allarcs.w.values + 0.0, (allarcs.a.values, allarcs.b.values)), shape=(N, N))
    zero = allarcs.w.values == 0
    if zero.any():            # csr drops explicit zeros: keep them as tiny epsilon only on S->F arcs
        M = sparse.csr_matrix((np.where(zero, 1e-12, allarcs.w.values), (allarcs.a.values, allarcs.b.values)), shape=(N, N))
    dist, pred = dijkstra(M, directed=True, indices=S, return_predecessors=True)
    label = np.full(N, -1)
    for node in np.flatnonzero(np.isfinite(dist)):
        if node == S or label[node] >= 0:
            continue
        chain = [node]
        while pred[chain[-1]] != S and label[chain[-1]] < 0:
            chain.append(pred[chain[-1]])
        top = chain[-1] if pred[chain[-1]] == S else label[chain[-1]]
        label[chain] = top
    return dist - 1e-12 * (dist > 0), pred, label, fac_nodes, S


def path_nodes(pred, node, S):
    out = [node]
    while pred[out[-1]] >= 0 and pred[out[-1]] != S:
        out.append(pred[out[-1]])
    return out


# =====================================================================================================
def main():
    t0 = time.time()
    build_id = time.strftime("%Y%m%dT%H%M%S")
    b06 = load_b06()
    freeze = json.loads((QA / "phase1_baseline_freeze.json").read_text(encoding="utf-8"))
    frozen_ok = lambda: all(sha(P / f) == h for f, h in freeze["files_sha256"].items())
    if not frozen_ok():
        sys.exit("STOP: Phase 1 frozen files changed")
    raw_before = {str(p): sha(p) for p in (P / "data/raw").rglob("*") if p.is_file()}
    gp_before = {l: b06.fingerprint_df(pyogrio.read_dataframe(GPKG, layer=l)) for l in pyogrio.list_layers(GPKG)[:, 0]}
    if OUT_GPKG.exists():
        sys.exit(f"STOP: {OUT_GPKG} exists")
    staged = OUT_DIR / f"_staging_{build_id}"
    staged.mkdir(parents=True)
    checks = []

    def chk(cid, desc, expected, actual, ok):
        checks.append({"id": cid, "check": desc, "expected": str(expected), "actual": str(actual), "passed": bool(ok)})
        log(("PASS " if ok else "FAIL ") + cid, desc, "|", actual)

    try:
        # ---------------- 2B rasters (GDAL in QGIS Python) -------------------------------------------------
        r = subprocess.run([str(OSGEO_PY), str(P / "analysis/08a_raster_windows.py"), str(staged)], capture_output=True, text=True, timeout=900)
        if "raster windows OK" not in r.stdout:
            raise RuntimeError("raster extraction failed: " + r.stdout[-2000:] + r.stderr[-2000:])
        npz = np.load(staged / "pop_windows.npz")
        dem = json.loads((staged / "dem_audit.json").read_text(encoding="utf-8"))
        loc = pyogrio.read_dataframe(GPKG, layer="localities")
        sa = pyogrio.read_dataframe(GPKG, layer="study_area").geometry.union_all()
        ext = pyogrio.read_dataframe(GPKG, layer="network_extent").geometry.union_all()
        pcbs = pcbs_table()
        chk("B1", "Locality identifiers: all 7 LOCCODEs found in the PCBS table (6-digit code = LOCCODE without '11')",
            7, len(pcbs), set(pcbs) == set(loc.LOCCODE))
        chk("B2", "Locality polygons do not overlap (camps are holes of Nablus, no double counting)",
            "sum area = union area", f"{loc.area.sum():.3f} vs {loc.union_all().area:.3f}", abs(loc.area.sum() - loc.union_all().area) < 1)
        comp, score, primary, alt, origins = population(loc, npz, pcbs)
        log("population scores (abs % error vs PCBS 2020):", score, "-> primary", primary)
        for role, O in origins.items():
            s = O.groupby("loccode")["pop"].sum()
            err = max(abs(s[c] - pcbs[c][2020]) for c in pcbs)
            chk(f"B3-{role}", f"Population conservation ({role}): origins sum to PCBS 2020 per locality",
                sum(v[2020] for v in pcbs.values()), f"{O['pop'].sum():.6f} (max locality error {err:.2e})", err < 1e-6)
            frac = O.groupby("cell_id").cell_fraction.sum()
            chk(f"B4-{role}", f"Partial cells ({role}): no grid cell allocated more than once (sum of fractions <= 1)",
                "<= 1", f"max {frac.max():.9f}", frac.max() <= 1 + 1e-9)
        chk("B5", "DEM coverage: no NoData cells inside the network extent (FABDEM, Copernicus)", 0,
            f"{dem['fabdem']['nodata_cells_in_extent']} / {dem['copernicus']['nodata_cells_in_extent']}",
            dem["fabdem"]["nodata_cells_in_extent"] == 0 and dem["copernicus"]["nodata_cells_in_extent"] == 0)

        F = facilities()
        hc_raw = json.loads((P / "data/raw/osm/2026-12-13/health_full_extent/response_raw.json").read_bytes())["elements"]
        chk("B6", "Facility reconciliation: Step 4 (171) + margin candidates (11) = facility table; no duplicate IDs",
            182, len(F), len(F) == 182 and F.fac_id.is_unique)

        # ---------------- 2C snapping ------------------------------------------------------------------------
        O = origins["primary"]
        Fs = F[F.eligible_sensitivity == 1].copy()                  # snap every facility usable in any scenario
        E, tree, thresholds, snaps, routing = {}, {}, {}, {}, {}
        for ver in VERSIONS:
            E[ver] = load_edges(ver)
            tree[ver] = shapely.STRtree(E[ver].geometry.values)
        # thresholds from observed distances (Inclusive = superset network), Tukey far-out fence; origin floor = half
        # the diagonal of a population grid cell (the point represents the whole cell)
        do, _ = nearest_candidates(E["inclusive"], tree["inclusive"], O.geometry.values)
        df_, _ = nearest_candidates(E["inclusive"], tree["inclusive"], Fs.geometry.values)
        q = lambda a: (np.percentile(a, 25), np.percentile(a, 75))
        q1o, q3o = q(do); q1f, q3f = q(df_)
        half_diag = float(np.sqrt(O.cell_area_m2.median()) * np.sqrt(2) / 2)
        thresholds = {"origin": max(q3o + 3 * (q3o - q1o), half_diag), "facility": q3f + 3 * (q3f - q1f)}
        dist_stats = {"origin": {"p50": float(np.median(do)), "p90": float(np.percentile(do, 90)), "p99": float(np.percentile(do, 99)),
                                 "max": float(do.max()), "q1": q1o, "q3": q3o, "tukey_far_fence": q3o + 3 * (q3o - q1o),
                                 "cell_half_diagonal": half_diag},
                      "facility": {"p50": float(np.median(df_)), "p90": float(np.percentile(df_, 90)), "max": float(df_.max()),
                                   "q1": q1f, "q3": q3f, "tukey_far_fence": thresholds["facility"]}}
        log("thresholds", thresholds)
        for ver in VERSIONS:
            so = snap_points(ver, E[ver], tree[ver], O.geometry.values, O.origin_id.values, "origin", thresholds["origin"])
            sf = snap_points(ver, E[ver], tree[ver], Fs.geometry.values, Fs.fac_id.values, "facility", thresholds["facility"])
            snaps[ver] = pd.concat([so, sf], ignore_index=True)
            routing[ver] = build_routing(ver, E[ver], snaps[ver])
            chk(f"C1-{ver}", f"{ver}: edge splitting conserves Phase 1 length_m on every split edge",
                "< 1e-6 m", f"{routing[ver]['n_split_edges']} split edges, max error {routing[ver]['split_max_err']:.2e} m",
                routing[ver]["split_max_err"] < 1e-6)
            A = routing[ver]["arcs"]
            M = sparse.csr_matrix((A.w, (A.a, A.b)), shape=(routing[ver]["n"],) * 2)
            chk(f"C2-{ver}", f"{ver}: split routing copy is symmetric (two-way walking, both directions preserved)", 0,
                f"{abs(M - M.T).max():.2e}", abs(M - M.T).max() < 1e-9)
            tot_phys = E[ver].length_m.sum()
            chk(f"C3-{ver}", f"{ver}: total physical length of the routing copy = frozen network", f"{tot_phys:.3f}",
                f"{A.w.sum() / 2:.3f}", abs(A.w.sum() / 2 - tot_phys) < 1e-3)

        # ---------------- 2D routing -------------------------------------------------------------------------
        res = O[["origin_id", "loccode", "pop", "geometry"]].copy()
        res["dist_extent_boundary_m"] = shapely.distance(res.geometry.values, ext.boundary)
        Fb = F[F.eligible_baseline == 1]
        route_store = {}
        for cat in CATS:
            fc = Fb[Fb.category == cat]
            tr_ = cKDTree(np.c_[fc.geometry.x, fc.geometry.y])
            d0, i0 = tr_.query(np.c_[res.geometry.x, res.geometry.y])
            res[f"m0_{cat}_m"] = d0
            res[f"m0_{cat}_fac"] = fc.fac_id.values[i0]
            res[f"m0_{cat}_edge_flag"] = (res.dist_extent_boundary_m < d0).astype(int)
            fxy = dict(zip(fc.fac_id, zip(fc.geometry.x, fc.geometry.y)))
            for ver in VERSIONS:
                R_ = routing[ver]
                sn = snaps[ver].set_index(["kind", "point_id"])
                okf = [(fid, float(sn.loc[("facility", fid), "connector_m"])) for fid in fc.fac_id
                       if sn.loc[("facility", fid), "snap_status"] == "snapped"]
                dist, pred, label, fac_nodes, S = route_category(R_, okf, None)
                route_store[(ver, cat)] = (dist, pred, label, fac_nodes, S)
                d1, f1, st, conn = [], [], [], []
                for oid in res.origin_id:
                    rr = sn.loc[("origin", oid)]
                    if rr.snap_status != "snapped":
                        d1.append(np.nan); f1.append(None); st.append("unsnapped"); conn.append(rr.connector_m); continue
                    node = R_["point_node"][("origin", oid)]
                    if not np.isfinite(dist[node]):
                        d1.append(np.nan); f1.append(None); st.append("unreachable_in_modeled_network"); conn.append(rr.connector_m); continue
                    d1.append(rr.connector_m + dist[node]); f1.append(fac_nodes[label[node]]); st.append("reachable"); conn.append(rr.connector_m)
                k = {"strict": "s", "inclusive": "i"}[ver]
                res[f"m1{k}_{cat}_m"] = d1
                res[f"m1{k}_{cat}_fac"] = f1
                res[f"m1{k}_{cat}_status"] = st
                e_same = np.array([np.hypot(px - fxy[f][0], py - fxy[f][1]) if f else np.nan
                                   for f, px, py in zip(f1, res.geometry.x, res.geometry.y)])
                res[f"m1{k}_{cat}_euclid_same_fac_m"] = e_same
                with np.errstate(invalid="ignore", divide="ignore"):
                    res[f"m1{k}_{cat}_detour"] = np.where(e_same >= 1.0, np.array(d1, float) / e_same, np.nan)
                res[f"m1{k}_{cat}_zero_euclid"] = ((e_same < 1.0) & np.isfinite(e_same)).astype(int)
                res[f"m1{k}_{cat}_edge_flag"] = ((res.dist_extent_boundary_m < np.array(d1, float)) & np.isfinite(d1)).astype(int)
                res[f"m1{k}_{cat}_origin_conn_m"] = conn
            res[f"diff_si_{cat}_m"] = res[f"m1s_{cat}_m"] - res[f"m1i_{cat}_m"]
            res[f"restriction_{cat}"] = np.select(
                [res[f"m1i_{cat}_status"].ne("reachable"), res[f"m1s_{cat}_status"].ne("reachable"),
                 res[f"diff_si_{cat}_m"] >= SUBSTANTIAL_M], ["not_reachable_inclusive", "reachable_inclusive_only",
                                                              "strict_longer_by_500m_plus"], "minor_or_none")
        # ---------------- validation of routing ---------------------------------------------------------------
        tot_pop = float(res["pop"].sum())
        for ver in VERSIONS:
            k = {"strict": "s", "inclusive": "i"}[ver]
            for cat in CATS:
                s = res.groupby(f"m1{k}_{cat}_status")["pop"].sum()
                chk(f"D1-{ver}-{cat}", f"{ver}/{cat}: population accounting reachable + unreachable + unsnapped = total",
                    f"{tot_pop:.3f}", f"{s.sum():.3f}", abs(s.sum() - tot_pop) < 1e-6)
        # independent check: unsplit frozen network (networkx) with endpoint formula, 30 origins x 2 versions x 2 categories
        rng = random.Random(7)
        for ver in VERSIONS:
            Ev = E[ver]
            G = nx.Graph()
            for r_ in Ev.itertuples():
                if G.has_edge(r_.u, r_.v):
                    G[r_.u][r_.v]["w"] = min(G[r_.u][r_.v]["w"], r_.length_m)
                else:
                    G.add_edge(r_.u, r_.v, w=r_.length_m)
            sn = snaps[ver].set_index(["kind", "point_id"])
            k = {"strict": "s", "inclusive": "i"}[ver]
            mism, maxd, n_tested = 0, 0.0, 0
            for cat in ("primary_care", "hospital"):
                ok_o = res.origin_id[res[f"m1{k}_{cat}_status"] == "reachable"].tolist()
                fc = Fb[Fb.category == cat]
                fsn = [sn.loc[("facility", f)] for f in fc.fac_id if sn.loc[("facility", f), "snap_status"] == "snapped"]
                for oid in rng.sample(ok_o, min(30, len(ok_o))):
                    ro = sn.loc[("origin", oid)]
                    eo = Ev.iloc[ro.edge_idx]
                    Lo, gl = eo.length_m, eo.geometry.length
                    da = nx.single_source_dijkstra_path_length(G, eo.u, weight="w")
                    db = nx.single_source_dijkstra_path_length(G, eo.v, weight="w")
                    best = np.inf
                    for rf in fsn:
                        ef = Ev.iloc[rf.edge_idx]
                        a_o, b_o = ro.offset_m / gl * Lo, (gl - ro.offset_m) / gl * Lo
                        a_f, b_f = rf.offset_m / ef.geometry.length * ef.length_m, (ef.geometry.length - rf.offset_m) / ef.geometry.length * ef.length_m
                        cand = [a_o + da.get(ef.u, np.inf) + a_f, a_o + da.get(ef.v, np.inf) + b_f,
                                b_o + db.get(ef.u, np.inf) + a_f, b_o + db.get(ef.v, np.inf) + b_f]
                        if rf.edge_idx == ro.edge_idx:
                            cand.append(abs(ro.offset_m - rf.offset_m) / gl * Lo)
                        best = min(best, min(cand) + rf.connector_m)
                    got = res.set_index("origin_id").loc[oid, f"m1{k}_{cat}_m"] - ro.connector_m
                    n_tested += 1
                    if abs(best - got) > 1e-6:
                        mism += 1
                    maxd = max(maxd, abs(best - got))
            chk(f"D2-{ver}", f"{ver}: routing matches an independent computation on the UNSPLIT frozen network (60 origin-category pairs)",
                "0 mismatches", f"{mism} mismatches of {n_tested}, max diff {maxd:.2e} m", mism == 0)
        # Strict vs Inclusive: identical snap positions -> Inclusive can never be longer
        ss, si = snaps["strict"].set_index(["kind", "point_id"]), snaps["inclusive"].set_index(["kind", "point_id"])
        viol, comparable, differ_snap = 0, 0, 0
        for cat in CATS:
            for r_ in res.itertuples():
                fs = getattr(r_, f"m1s_{cat}_fac")
                if getattr(r_, f"m1s_{cat}_status") != "reachable":
                    continue
                a_, b_ = ss.loc[("origin", r_.origin_id)], si.loc[("origin", r_.origin_id)]
                fa_, fb_ = ss.loc[("facility", fs)], si.loc[("facility", fs)]
                same = (abs(a_.snap_x - b_.snap_x) < 1e-6 and abs(a_.snap_y - b_.snap_y) < 1e-6 and abs(fa_.snap_x - fb_.snap_x) < 1e-6
                        and abs(fa_.snap_y - fb_.snap_y) < 1e-6 and fb_.snap_status == "snapped")
                if not same:
                    differ_snap += 1
                    continue
                comparable += 1
                if not (getattr(r_, f"m1i_{cat}_m") <= getattr(r_, f"m1s_{cat}_m") + 1e-6):
                    viol += 1
        chk("D3", "Strict vs Inclusive: with identical snap positions, Inclusive distance is never longer than Strict",
            "0 violations", f"{viol} violations in {comparable} comparable origin-category pairs; {differ_snap} pairs differ in snap position",
            viol == 0)
        # components: reachable pairs always share the component of the facility edge
        cviol = 0
        for ver in VERSIONS:
            k = {"strict": "s", "inclusive": "i"}[ver]
            sn = snaps[ver].set_index(["kind", "point_id"])
            for cat in CATS:
                m = res[f"m1{k}_{cat}_status"] == "reachable"
                co = sn.loc[[("origin", o) for o in res.origin_id[m]], "component_id"].values
                cf = sn.loc[[("facility", f) for f in res[f"m1{k}_{cat}_fac"][m]], "component_id"].values
                cviol += int((co != cf).sum())
        chk("D4", "No artificial reconnection: every origin-facility result lies within one Phase 1 component", 0, cviol, cviol == 0)
        chk("D5", "Geometry validity (origins, facilities)", 0,
            int((~res.is_valid).sum() + (~F.is_valid).sum()), bool(res.is_valid.all() and F.is_valid.all()))

        # ---------------- summaries ----------------------------------------------------------------------------
        summ = []
        groups = [("ALL", res)] + [(c, res[res.loccode == c]) for c in sorted(res.loccode.unique())]
        for gname, g in groups:
            gp = g["pop"].sum()
            for cat in CATS:
                for model, col, stc in [("M0", f"m0_{cat}_m", None), ("M1_strict", f"m1s_{cat}_m", f"m1s_{cat}_status"),
                                        ("M1_inclusive", f"m1i_{cat}_m", f"m1i_{cat}_status")]:
                    d = g[col].values
                    w = g["pop"].values
                    rec = {"locality": gname, "category": cat, "model": model, "population": gp,
                           "mean_m": float(np.nansum(d * w) / w[np.isfinite(d)].sum()) if np.isfinite(d).any() else np.nan,
                           "median_m": wquant(d, w, 0.5), "p90_m": wquant(d, w, 0.9)}
                    for b in BANDS_M:
                        rec[f"pop_within_{b}m_pct"] = 100 * w[np.isfinite(d) & (d <= b)].sum() / gp
                    if stc:
                        for s_ in ("unsnapped", "unreachable_in_modeled_network"):
                            rec[f"{s_}_pop"] = float(g.loc[g[stc] == s_, "pop"].sum())
                            rec[f"{s_}_pct"] = 100 * rec[f"{s_}_pop"] / gp
                        k = model[-9:] == "inclusive" and "i" or "s"
                        dt = g[f"m1{k}_{cat}_detour"].values
                        rec["detour_median"] = wquant(dt, w, 0.5)
                        rec["detour_p90"] = wquant(dt, w, 0.9)
                        rec["zero_euclid_pop"] = float(g.loc[g[f"m1{k}_{cat}_zero_euclid"] == 1, "pop"].sum())
                        rec["edge_effect_pop_pct"] = 100 * g.loc[g[f"m1{k}_{cat}_edge_flag"] == 1, "pop"].sum() / gp
                        rec["nearest_fac_same_as_M0_pct"] = 100 * g.loc[g[f"m1{k}_{cat}_fac"] == g[f"m0_{cat}_fac"], "pop"].sum() / gp
                    else:
                        rec["edge_effect_pop_pct"] = 100 * g.loc[g[f"m0_{cat}_edge_flag"] == 1, "pop"].sum() / gp
                    summ.append(rec)
                rc = g.groupby(f"restriction_{cat}")["pop"].sum()
                for kk, vv in rc.items():
                    summ.append({"locality": gname, "category": cat, "model": f"strict_vs_inclusive:{kk}", "population": vv,
                                 "pct": 100 * vv / gp})
        summary = pd.DataFrame(summ)
        loc_names = dict(zip(loc.LOCCODE, loc.NAMEEN))
        summary["locality_name"] = summary.locality.map(lambda c: loc_names.get(c, "Study area (all 7 localities)"))
        res["locality"] = res.loccode.map(loc_names)
        for cat in CATS:   # relative "poorly served": population-weighted top decile of M1 Inclusive distance
            p90 = wquant(res[f"m1i_{cat}_m"], res["pop"], 0.9)
            res[f"poorly_served_{cat}"] = np.where(res[f"m1i_{cat}_status"] != "reachable", "not_reachable_or_unsnapped",
                                                   np.where(res[f"m1i_{cat}_m"] > p90, "top_decile_distance", "")).astype(str)

        # representative routes (primary care, Inclusive + Strict): median, p90, largest Strict-Inclusive difference
        routes = []
        for ver in VERSIONS:
            k = {"strict": "s", "inclusive": "i"}[ver]
            dist, pred, label, fac_nodes, S = route_store[(ver, "primary_care")]
            R_ = routing[ver]
            A = R_["arcs"]
            arc_best = A.sort_values("w").drop_duplicates(["a", "b"]).set_index(["a", "b"])
            ok = res[res[f"m1{k}_primary_care_status"] == "reachable"].sort_values(f"m1{k}_primary_care_m")
            picks = {"median": ok.iloc[len(ok) // 2].origin_id, "p90": ok.iloc[int(len(ok) * 0.9)].origin_id,
                     "max_strict_minus_inclusive": res.loc[res["diff_si_primary_care_m"].idxmax(), "origin_id"]}
            sn = snaps[ver].set_index(["kind", "point_id"])
            for why, oid in picks.items():
                if ("origin", oid) not in R_["point_node"] or res.set_index("origin_id").loc[oid, f"m1{k}_primary_care_status"] != "reachable":
                    continue
                pn = path_nodes(pred, R_["point_node"][("origin", oid)], S)
                lines = []
                for a_, b_ in zip(pn[:-1], pn[1:]):
                    if b_ in fac_nodes or a_ in fac_nodes:
                        continue
                    ar = arc_best.loc[(a_, b_)]
                    g = E[ver].geometry.iloc[int(ar.edge_idx)]
                    lines.append(substring(g, ar.s0, ar.s1) if ar.part else g)
                fid = fac_nodes[label[R_["point_node"][("origin", oid)]]]
                o_pt = res.set_index("origin_id").loc[oid, "geometry"]
                geom = shapely.line_merge(shapely.MultiLineString([l for l in lines if l.length > 0])) if lines else shapely.LineString()
                routes.append({"version": ver, "category": "primary_care", "case": why, "origin_id": oid, "fac_id": fid,
                               "network_m": float(dist[R_["point_node"][("origin", oid)]]) - float(sn.loc[("facility", fid), "connector_m"]),
                               "origin_connector_m": float(sn.loc[("origin", oid), "connector_m"]),
                               "facility_connector_m": float(sn.loc[("facility", fid), "connector_m"]),
                               "total_m": float(res.set_index("origin_id").loc[oid, f"m1{k}_primary_care_m"]),
                               "route_geometry_length_m": float(shapely.length(geom)), "geometry": geom})
        rt = gpd.GeoDataFrame(routes, geometry="geometry", crs="EPSG:28191")
        okr = all(abs(r_.route_geometry_length_m - r_.network_m) < 0.01 for r_ in rt.itertuples())
        chk("D6", "Representative routes: drawn route length = computed network distance", "< 0.01 m",
            [f"{r_.version}/{r_.case}: {r_.route_geometry_length_m - r_.network_m:+.4f}" for r_ in rt.itertuples()], okr)

        # ---------------- output tables -------------------------------------------------------------------------
        snap_all = pd.concat(snaps.values(), ignore_index=True)
        pt = {("origin", o): g for o, g in zip(O.origin_id, O.geometry)}
        pt.update({("facility", f): g for f, g in zip(Fs.fac_id, Fs.geometry)})
        conns = gpd.GeoDataFrame(snap_all.drop(columns=["edge_idx"]),
                                 geometry=[shapely.LineString([pt[(k_, i_)], (x_, y_)]) for k_, i_, x_, y_ in
                                           zip(snap_all.kind, snap_all.point_id, snap_all.snap_x, snap_all.snap_y)], crs="EPSG:28191")
        exc = conns[(conns.snap_status != "snapped") | (conns.ambiguous_component == 1) |
                    (conns.selection_rule != "nearest")].copy()
        exc["geometry"] = [pt[(k_, i_)] for k_, i_ in zip(exc.kind, exc.point_id)]
        locpop = loc[["LOCCODE", "NAMEEN", "NAMEAR", "geometry"]].copy()
        for yr in range(2017, 2022):
            locpop[f"pcbs_{yr}"] = locpop.LOCCODE.map(lambda c: pcbs[c][yr])
        for (ds, yr), g in comp.groupby(["dataset", "year"]):
            m = dict(zip(g.loccode, g.grid_sum_area_weighted))
            locpop[f"{ds}_{yr}_sum"] = locpop.LOCCODE.map(m)
        locpop["worldpop2020_to_pcbs2020"] = locpop.worldpop_2020_sum / locpop.pcbs_2020
        locpop["ghs2020_to_pcbs2020"] = locpop.ghs_2020_sum / locpop.pcbs_2020
        locpop["selected_population_2020"] = locpop.pcbs_2020
        locpop["origins_primary"] = locpop.LOCCODE.map(O.groupby("loccode").size())
        vn = pd.concat([routing[v]["vnodes"] for v in VERSIONS if routing[v]["vnodes"] is not None], ignore_index=True)
        Fout = F.copy()
        for ver in VERSIONS:
            sn = snaps[ver][snaps[ver].kind == "facility"].set_index("point_id")
            k = {"strict": "s", "inclusive": "i"}[ver]
            Fout[f"snap_{k}_status"] = Fout.fac_id.map(sn.snap_status).fillna("not_snapped_ineligible")
            Fout[f"snap_{k}_connector_m"] = Fout.fac_id.map(sn.connector_m)
            Fout[f"snap_{k}_component"] = Fout.fac_id.map(sn.component_id)
        Oout = res.merge(O[["origin_id", "cell_id", "cell_value", "cell_fraction", "piece_area_m2", "pop_raw", "point_method"]], on="origin_id")
        for ver in VERSIONS:
            sn = snaps[ver][snaps[ver].kind == "origin"].set_index("point_id")
            k = {"strict": "s", "inclusive": "i"}[ver]
            for c_ in ("snap_status", "connector_m", "physical_edge_uid", "component_id", "ambiguous_component", "selection_rule"):
                Oout[f"snap_{k}_{c_}"] = Oout.origin_id.map(sn[c_])
        Oalt = origins["alternative"][["origin_id", "loccode", "cell_id", "cell_fraction", "pop_raw", "pop", "dataset", "geometry"]]
        Fout["osm_timestamp"] = Fout.osm_timestamp.astype(str)
        layers = {"locality_population_comparison": gpd.GeoDataFrame(locpop, geometry="geometry", crs="EPSG:28191"),
                  "population_origins": gpd.GeoDataFrame(Oout, geometry="geometry", crs="EPSG:28191"),
                  "population_origins_alternative": Oalt,
                  "facilities_phase2": Fout, "snap_connectors": conns, "snap_exceptions": exc, "virtual_nodes": vn,
                  "representative_routes": rt}
        for name, df in layers.items():
            df.to_file(staged / "nablus_accessibility.gpkg", layer=name, driver="GPKG", engine="pyogrio")
        tables = {"population_dataset_comparison": comp, "accessibility_summary": summary}
        for name, df in tables.items():
            pyogrio.write_dataframe(df, staged / "nablus_accessibility.gpkg", layer=name, driver="GPKG")
        for name, df in layers.items():
            back = pyogrio.read_info(staged / "nablus_accessibility.gpkg", layer=name)["features"]
            chk(f"E1-{name}", f"staged layer {name} written completely", len(df), back, back == len(df))

        # ---------------- protection + commit ---------------------------------------------------------------------
        chk("P1", "Phase 1 frozen files unchanged", True, frozen_ok(), frozen_ok())
        raw_after = {str(p): sha(p) for p in (P / "data/raw").rglob("*") if p.is_file()}
        chk("P2", "Raw data unchanged (no new/changed files)", len(raw_before), len(raw_after), raw_after == raw_before)
        gp_after = {l: b06.fingerprint_df(pyogrio.read_dataframe(GPKG, layer=l)) for l in pyogrio.list_layers(GPKG)[:, 0]}
        chk("P3", "Main GeoPackage: all layers' content unchanged", len(gp_before), len(gp_after), gp_after == gp_before)
        failed = [c for c in checks if not c["passed"]]
        qa = {"build_id": build_id, "population": {"pcbs": pcbs, "selection_scores_abs_pct_error_2020": score, "primary": primary,
                                                    "alternative": alt, "reference_year": 2020,
                                                    "origins_primary": len(O), "origins_alternative": len(origins["alternative"]),
                                                    "total_population": tot_pop},
              "dem_audit": dem, "snapping": {"thresholds_m": thresholds, "observed_distances": dist_stats, "delta_m": DELTA_M,
                                             "status_counts": snap_all.groupby(["version", "kind", "snap_status"]).size().rename("n").reset_index().to_dict("records"),
                                             "ambiguous": snap_all.groupby(["version", "kind"]).ambiguous_component.sum().to_dict().__repr__(),
                                             "ground_level_rule_applied": int((snap_all.selection_rule != "nearest").sum())},
              "facilities": {"baseline_counts": F[F.eligible_baseline == 1].category.value_counts().to_dict(),
                             "sensitivity_counts": F[F.eligible_sensitivity == 1].category_tagged.value_counts().to_dict(),
                             "category_counts_all": F.category.value_counts().to_dict(),
                             "raw_objects_step2a": len(hc_raw)},
              "validation": {"total": len(checks), "passed": len(checks) - len(failed), "failed": [c["id"] for c in failed]}}
        (staged / "step2bcd_qa.json").write_text(json.dumps(qa, ensure_ascii=False, indent=1, default=str), encoding="utf-8")
        pd.DataFrame(checks).to_csv(staged / "step2bcd_validation.csv", index=False, encoding="utf-8-sig")
        summary.to_csv(staged / "step2d_accessibility_summary.csv", index=False, encoding="utf-8-sig")
        if failed:
            log("STOP: validation failed - nothing committed; staging kept at", staged)
            for c in failed:
                log("   ", c)
            sys.exit(1)
        for f in ("step2bcd_qa.json", "step2bcd_validation.csv", "step2d_accessibility_summary.csv"):
            if (QA / f).exists():
                raise RuntimeError(f"{f} exists")
        os.replace(staged / "nablus_accessibility.gpkg", OUT_GPKG)
        for f in ("step2bcd_qa.json", "step2bcd_validation.csv", "step2d_accessibility_summary.csv"):
            os.replace(staged / f, QA / f)
        man = {"build_id": build_id, "outputs_sha256": {str(p.relative_to(P)): sha(p) for p in
                                                        [OUT_GPKG] + [QA / f for f in ("step2bcd_qa.json", "step2bcd_validation.csv",
                                                                                       "step2d_accessibility_summary.csv")]},
               "scripts_sha256": {f: sha(P / f) for f in ("analysis/08_phase2_baseline_access.py", "analysis/08a_raster_windows.py")},
               "runtime_s": round(time.time() - t0, 1)}
        (QA / "step2bcd_manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
        npz.close()
        shutil.rmtree(staged)
        log("COMMITTED", OUT_GPKG, "in", round(time.time() - t0), "s")
    except SystemExit:
        raise
    except BaseException:
        log("FAILED - staging kept for inspection:", staged)
        raise


if __name__ == "__main__":
    main()
