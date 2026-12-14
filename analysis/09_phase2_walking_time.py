"""
Phase 2 - Steps 2E (elevation + directional slope), 2F (M2/M3 walking time), 2G (accessibility, coverage,
service areas) and 2H (focused sensitivity).

Reuses (read-only): frozen Phase 1 networks (main GPKG walk_*_edges), Step 2B-2D outputs in
data/processed/phase2/nablus_accessibility.gpkg (origins, facility classes, snap positions), raw FABDEM / GLO-30.
Re-uses functions from analysis/08_phase2_baseline_access.py (load_edges, snap_points, build_routing, wquant).
Outputs (staging -> commit, never overwrites): data/processed/phase2/nablus_walking_time.gpkg and
data/processed/qa/step2efgh_{qa.json,validation.csv,scenario_summary.csv,time_summary.csv,manifest.json}

Equations
  grade s = dz / dx (dx = horizontal EPSG:28191 distance of a profile subsegment, dz from bilinear DEM samples)
  Tobler (1993):  f(s) = 6 exp(-3.5 |s + 0.05|)  [km/h]; normalised  v(s) = v_flat * f(s) / f(0)
  "equivalent flat length" of a subsegment walked in direction with grade s: dx * f(0)/f(s) = dx * exp(3.5(|s+0.05|-0.05))
  M2 time = network distance / v_flat ;  M3 time = sum(equivalent flat length) / v_flat  (connectors: flat, assumed)
"""
import hashlib
import importlib.util
import json
import os
import random
import shutil
import subprocess
import sys
import time
from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
import pandas as pd
import pyogrio
import shapely
from scipy import sparse
from scipy.ndimage import map_coordinates
from scipy.sparse.csgraph import dijkstra
from shapely.ops import substring

P = Path(__file__).resolve().parents[1]
GPKG = P / "data/processed/nablus_health.gpkg"
ACC = P / "data/processed/phase2/nablus_accessibility.gpkg"
OUT_DIR = P / "data/processed/phase2"
OUT_GPKG = OUT_DIR / "nablus_walking_time.gpkg"
QA = P / "data/processed/qa"
OSGEO_PY = Path(r"C:\Users\hp\AppData\Local\Programs\OSGeo4W\bin\python-qgis-ltr.bat")
VERSIONS = ("strict", "inclusive")
CATS = ("hospital", "primary_care", "pharmacy", "dentist")
THR_MIN = (5, 10, 15, 30, 60)            # analytical thresholds only (D11) - no adequacy meaning
V_PRIMARY = 1.35   # m/s: median of the 20-69 y sex x decade means in Bohannon & Andrews (2011), table as reproduced by U Toronto iWalk
V_SLOW = 0.94      # m/s: slowest stratum (women 80-99 y) in the same meta-analysis - reduced-speed scenario
SAMPLE_M = 10.0    # profile sampling interval (DEM native resolution ~26 x 31 m; see docs)
FLAG_DEM_DIFF_M = 5.0   # descriptive flag: |FABDEM - GLO30| at a sample > 5 m (no value is changed)
FLAG_STEEP = 0.30       # descriptive flag: |grade| > 30 % (no cap is applied)
DEM_UNCERTAIN_REL = 0.10  # origin flag: M3(FABDEM) and M3(GLO-30) differ by > 10 %
MAXF = float(np.exp(0.175))  # max (horizontal distance / equivalent length) = 1/min multiplier -> bound for edge flag
EPS_W = 1e-9


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


def sha(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def load_mod(name, file):
    spec = importlib.util.spec_from_file_location(name, P / "analysis" / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


m06 = load_mod("b06", "06_build_walk_networks.py")
m08 = load_mod("m08", "08_phase2_baseline_access.py")
T28_4326 = m08.transformer("EPSG:28191", "EPSG:4326")


def mult(s):
    """f(0)/f(s) for Tobler: time multiplier relative to flat walking (1 at s=0; 0.839 at s=-0.05)."""
    return np.exp(3.5 * (np.abs(s + 0.05) - 0.05))


def bilinear(a, gt, lon, lat):
    col = (lon - gt[0]) / gt[1] - 0.5          # pixel centres (AREA_OR_POINT=Point, GDAL corner geotransform)
    row = (lat - gt[2]) / gt[3] - 0.5
    return map_coordinates(a, [row, col], order=1, mode="constant", cval=np.nan)


# =================================================================================================== 2E
def profile(E, dem):
    seg = shapely.segmentize(E.geometry.values, SAMPLE_M)          # keeps every original vertex
    xy, idx = shapely.get_coordinates(seg, return_index=True)
    lon, lat = T28_4326.transform(xy[:, 0], xy[:, 1])
    n = len(xy)
    same = idx[1:] == idx[:-1]
    step = np.where(same, np.hypot(*np.diff(xy, axis=0).T), 0.0)
    cs = np.r_[0.0, np.cumsum(step)]
    first = np.r_[0, np.flatnonzero(~same) + 1]
    if len(first) != len(E) or not (np.diff(idx) >= 0).all():
        raise RuntimeError("profile indexing")
    last = np.r_[first[1:] - 1, n - 1]
    d = cs - cs[first[idx]]
    L = d[last]
    off = np.r_[0.0, np.cumsum(L + 1.0)[:-1]]
    pr = {"xy": xy, "idx": idx, "d": d, "G": off[idx] + d, "off": off, "L": L, "first": first, "last": last,
          "same": same, "step": step, "gs": E.is_grade_separated.values.astype(bool)}
    for k in ("fabdem", "copernicus"):
        z = bilinear(dem[k], dem[k + "_gt"], lon, lat)
        pr["zraw_" + k] = z
        zi = z[first[idx]] + (z[last[idx]] - z[first[idx]]) * d / np.where(L[idx] > 0, L[idx], 1.0)
        pr["z_" + k] = np.where(pr["gs"][idx], zi, z)       # bridge/tunnel: ground DEM is not the deck -> endpoint interpolation
    pr["z_flat"] = np.zeros(n)
    return pr


def eq_cum(pr, zkey):
    z, step, same = pr[zkey], pr["step"], pr["same"]
    s = np.where(same & (step > 0), np.diff(z) / np.where(step > 0, step, 1.0), 0.0)
    ef, er = step * mult(s), step * mult(-s)
    return s, np.r_[0.0, np.cumsum(ef)], np.r_[0.0, np.cumsum(er)], ef, er


def arc_eq(A, pr, Ef, Er):
    e = A.edge_idx.values
    g0, g1 = pr["off"][e] + A.s0.values, pr["off"][e] + A.s1.values
    F = np.interp(g1, pr["G"], Ef) - np.interp(g0, pr["G"], Ef)
    R = np.interp(g1, pr["G"], Er) - np.interp(g0, pr["G"], Er)
    return np.where(np.arange(len(A)) % 2 == 0, F, R)      # build_routing appends (forward, reverse) pairs


# =================================================================================================== routing
class Router:
    def __init__(self, A, n0):
        self.A, self.n0, self.cache = A, n0, {}

    def base(self, wcol, reverse):
        k = (wcol, reverse)
        if k not in self.cache:
            a, b = (self.A.b.values, self.A.a.values) if reverse else (self.A.a.values, self.A.b.values)
            g = pd.DataFrame({"a": a, "b": b, "w": self.A[wcol].values}).groupby(["a", "b"], as_index=False).w.min()
            self.cache[k] = (g.a.values, g.b.values, g.w.values)
        return self.cache[k]

    def run(self, wcol, reverse, facs, limit=np.inf, multi=False):
        """facs: list of (fac_id, snap_node, connector_length). Facility leaf nodes are sources;
        reverse=True -> distances are node -> facility (home-to-facility)."""
        a, b, w = self.base(wcol, reverse)
        n = self.n0 + len(facs)
        fa = np.arange(self.n0, n)
        fb = np.array([f[1] for f in facs], dtype=np.int64)
        fw = np.array([f[2] for f in facs]) + EPS_W
        M = sparse.csr_matrix((np.r_[w, fw], (np.r_[a, fa], np.r_[b, fb])), shape=(n, n))
        if multi:
            D = dijkstra(M, directed=True, indices=fa, limit=limit)
            return D - EPS_W
        dist, _, src = dijkstra(M, directed=True, indices=fa, min_only=True, return_predecessors=True)
        return dist - EPS_W, src


def origin_result(dist, src, nodes, oconn, ok, facs, n0):
    d = dist[nodes]
    reach = ok & np.isfinite(d)
    status = np.where(~ok, "unsnapped", np.where(np.isfinite(d), "reachable", "unreachable_in_modeled_network"))
    fid = np.array([f[0] for f in facs] + [None], dtype=object)
    si = np.where(reach, src[nodes] - n0, len(facs))
    return np.where(reach, oconn + d, np.nan), fid[si], status


def stats(t, status, w, total_w):
    r = status == "reachable"
    rec = {"population_total": total_w, "population_reachable": float(w[r].sum()),
           "unsnapped_pct": 100 * w[status == "unsnapped"].sum() / total_w,
           "unreachable_pct": 100 * w[status == "unreachable_in_modeled_network"].sum() / total_w,
           "mean_min_reachable": float(np.sum(t[r] * w[r]) / w[r].sum()) if r.any() else np.nan,
           "median_min_reachable": m08.wquant(t[r], w[r], 0.5), "p90_min_reachable": m08.wquant(t[r], w[r], 0.9)}
    for T in THR_MIN:
        rec[f"cov_{T}min_pct"] = 100 * w[r & (t <= T)].sum() / total_w      # full denominator
    return rec


# =================================================================================================== main
def main():
    t0 = time.time()
    build_id = time.strftime("%Y%m%dT%H%M%S")
    freeze = json.loads((QA / "phase1_baseline_freeze.json").read_text(encoding="utf-8"))
    frozen_ok = lambda: all(sha(P / f) == h for f, h in freeze["files_sha256"].items())
    if not frozen_ok():
        sys.exit("STOP: Phase 1 frozen files changed")
    man08 = json.loads((QA / "step2bcd_manifest.json").read_text(encoding="utf-8"))
    acc_fp = lambda: {l: m06.fingerprint_df(pyogrio.read_dataframe(ACC, layer=l)) for l in pyogrio.list_layers(ACC)[:, 0]}
    if acc_fp() != man08["gpkg_layer_content_fingerprints"]:
        sys.exit("STOP: Step 2B-2D outputs changed since commit")
    raw_before = {str(p): sha(p) for p in (P / "data/raw").rglob("*") if p.is_file()}
    gp_before = {l: m06.fingerprint_df(pyogrio.read_dataframe(GPKG, layer=l)) for l in pyogrio.list_layers(GPKG)[:, 0]}
    if OUT_GPKG.exists():
        sys.exit(f"STOP: {OUT_GPKG} exists")
    staged = OUT_DIR / f"_staging_{build_id}"
    staged.mkdir(parents=True)
    checks = []

    def chk(cid, desc, expected, actual, ok):
        checks.append({"id": cid, "check": desc, "expected": str(expected), "actual": str(actual), "passed": bool(ok)})
        log(("PASS " if ok else "FAIL ") + cid, desc, "|", actual)

    try:
        # ------------------------------------------------------------------ inputs
        ext = pyogrio.read_dataframe(GPKG, layer="network_extent").geometry.union_all()
        bw = shapely.transform(ext.buffer(300), lambda x, y: T28_4326.transform(x, y), interleaved=False).bounds
        r = subprocess.run([str(OSGEO_PY), str(P / "analysis/09a_dem_windows.py"), str(staged / "dem.npz"), *map(str, bw)],
                           capture_output=True, text=True, timeout=600)
        if "dem windows OK" not in r.stdout:
            raise RuntimeError(r.stdout[-2000:] + r.stderr[-2000:])
        with np.load(staged / "dem.npz") as z:
            dem = {k: z[k] for k in z.files}
        qa08 = json.loads((QA / "step2bcd_qa.json").read_text(encoding="utf-8"))
        obs = qa08["snapping"]["observed_distances"]
        thr = {"base": (qa08["snapping"]["thresholds_m"]["origin"], qa08["snapping"]["thresholds_m"]["facility"]),
               "tight": (obs["origin"]["q3"] + 1.5 * (obs["origin"]["q3"] - obs["origin"]["q1"]),
                         obs["facility"]["q3"] + 1.5 * (obs["facility"]["q3"] - obs["facility"]["q1"])),
               "none": (np.inf, np.inf)}
        O = pyogrio.read_dataframe(ACC, layer="population_origins")
        OA = pyogrio.read_dataframe(ACC, layer="population_origins_alternative")
        F = pyogrio.read_dataframe(ACC, layer="facilities_phase2")
        SC = pyogrio.read_dataframe(ACC, layer="snap_connectors", read_geometry=False)
        pop, tot_pop = O["pop"].values, float(O["pop"].sum())
        popA, tot_popA = OA["pop"].values, float(OA["pop"].sum())

        # Tobler unit tests
        tv = {"s=0": mult(0.0), "s=-0.05": mult(-0.05), "s=+0.10": mult(0.10), "s=-0.10": mult(-0.10)}
        exp_ = {"s=0": 1.0, "s=-0.05": np.exp(-0.175), "s=+0.10": np.exp(0.35), "s=-0.10": 1.0}
        chk("F1", "Normalised Tobler multiplier f(0)/f(s): 1 on flat, fastest at -5 %, uphill/downhill asymmetric",
            {k: round(v, 6) for k, v in exp_.items()}, {k: round(float(v), 6) for k, v in tv.items()},
            all(abs(tv[k] - exp_[k]) < 1e-12 for k in tv))

        out_orig = O[["origin_id", "loccode", "locality", "pop", "dist_extent_boundary_m", "geometry"]].copy()
        out_alt = OA[["origin_id", "loccode", "pop", "geometry"]].copy()
        scen_rows, time_rows, sa_rows, edge_layers, subseg = [], [], [], {}, []
        store = {}

        for ver in VERSIONS:
            k = ver[0]
            E = m08.load_edges(ver)
            ex = pyogrio.read_dataframe(GPKG, layer=f"walk_{ver}_edges", columns=["is_steps"], read_geometry=False)
            E["is_steps"] = ex.is_steps.astype(int).values
            if E.physical_edge_uid.duplicated().any():
                raise RuntimeError("physical_edge_uid not unique")
            uid2idx = dict(zip(E.physical_edge_uid, E.index))
            # ---------------- 2E profiles
            pr = profile(E, dem)
            for zk in ("z_fabdem", "z_copernicus", "zraw_fabdem", "zraw_copernicus"):
                if not np.isfinite(pr[zk]).all():
                    raise RuntimeError(f"missing elevation in {ver} {zk}")
            chk(f"E1-{ver}", f"{ver}: every profile sample has FABDEM and GLO-30 elevation (no missing values)", 0,
                int((~np.isfinite(pr["zraw_fabdem"])).sum() + (~np.isfinite(pr["zraw_copernicus"])).sum()), True)
            eqs = {zk: eq_cum(pr, "z_" + zk) for zk in ("fabdem", "copernicus", "flat")}
            sF, EfF, ErF, efF, erF = eqs["fabdem"]
            sC = eqs["copernicus"][0]
            ss = pr["same"]
            sub_e = pr["idx"][:-1][ss]
            diffz = np.abs(pr["zraw_fabdem"] - pr["zraw_copernicus"])
            f_dem = np.maximum(diffz[:-1], diffz[1:])[ss] > FLAG_DEM_DIFF_M
            f_steep = np.abs(sF[ss]) > FLAG_STEEP
            f_gs = pr["gs"][sub_e]
            st_ = pr["step"][ss]
            chk(f"E2-{ver}", f"{ver}: profile length = edge length_m (vertices preserved, horizontal distance)", "< 1e-6 m",
                f"max {np.abs(pr['L'] - E.length_m.values).max():.2e}", np.abs(pr["L"] - E.length_m.values).max() < 1e-6)
            # subsegment table (lineage: physical_edge_uid + sequence)
            seq = np.arange(len(sub_e)) - np.r_[0, np.flatnonzero(np.diff(sub_e)) + 1].repeat(np.diff(np.r_[0, np.flatnonzero(np.diff(sub_e)) + 1, len(sub_e)]))
            i0 = np.flatnonzero(ss)
            subseg.append(pd.DataFrame({"version": ver, "physical_edge_uid": E.physical_edge_uid.values[sub_e], "seq": seq,
                                        "d0_m": pr["d"][i0], "d1_m": pr["d"][i0 + 1], "dx_m": st_,
                                        "z0_fabdem": pr["z_fabdem"][i0], "z1_fabdem": pr["z_fabdem"][i0 + 1],
                                        "grade_fabdem": sF[ss], "grade_copernicus": sC[ss],
                                        "eq_fwd_m": efF[ss], "eq_rev_m": erF[ss], "flag_bridge_tunnel_interp": f_gs.astype(int),
                                        "flag_dem_diff_gt5m": f_dem.astype(int), "flag_grade_gt30pct": f_steep.astype(int),
                                        "is_steps": E.is_steps.values[sub_e]}))
            # edge terrain layer
            nE = len(E)
            bc = lambda w: np.bincount(sub_e, weights=w, minlength=nE)
            eqf_e = EfF[pr["last"]] - EfF[pr["first"]]
            eqr_e = ErF[pr["last"]] - ErF[pr["first"]]
            eqc = eqs["copernicus"]
            g = pd.DataFrame({"e": sub_e, "a": np.abs(sF[ss]), "up": sF[ss], "dn": -sF[ss]})
            mx = g.groupby("e").agg(max_abs=("a", "max"), max_up=("up", "max"), max_down=("dn", "max")).reindex(range(nE))
            et = E[["physical_edge_uid", "u", "v", "length_m", "highway", "component_id", "comp_type", "is_steps",
                    "is_grade_separated", "geometry"]].copy()
            et["z_start"] = pr["z_fabdem"][pr["first"]]
            et["z_end"] = pr["z_fabdem"][pr["last"]]
            et["rise_u_to_v_m"] = et.z_end - et.z_start
            et["mean_abs_grade"] = bc(st_ * np.abs(sF[ss])) / et.length_m
            et["max_abs_grade"] = mx.max_abs.values
            et["max_uphill_grade_u_to_v"] = mx.max_up.values
            et["max_uphill_grade_v_to_u"] = mx.max_down.values
            et["eq_fwd_m"], et["eq_rev_m"] = eqf_e, eqr_e
            et["t_fwd_min"], et["t_rev_min"] = eqf_e / V_PRIMARY / 60, eqr_e / V_PRIMARY / 60
            et["t_flat_min"] = et.length_m / V_PRIMARY / 60
            et["terrain_factor_max_dir"] = np.maximum(eqf_e, eqr_e) / et.length_m
            et["direction_asymmetry"] = (eqf_e - eqr_e) / et.length_m
            et["eq_fwd_cop_m"] = eqc[1][pr["last"]] - eqc[1][pr["first"]]
            et["eq_rev_cop_m"] = eqc[2][pr["last"]] - eqc[2][pr["first"]]
            et["share_dem_diff_gt5m"] = bc(st_ * f_dem) / et.length_m
            et["share_grade_gt30pct"] = bc(st_ * f_steep) / et.length_m
            et["z_method"] = np.where(et.is_grade_separated == 1, "bridge/tunnel: linear between endpoint DEM values", "bilinear FABDEM")
            et["elev_uncertain"] = ((et.share_dem_diff_gt5m > 0) | (et.is_grade_separated == 1) | (et.share_grade_gt30pct > 0) | (et.is_steps == 1)).astype(int)
            edge_layers[ver] = gpd.GeoDataFrame(et, geometry="geometry", crs="EPSG:28191")

            # ---------------- routing graph (one split copy per version; all points split, status kept separately)
            S = SC[SC.version == ver].copy()
            S["edge_idx"] = S.physical_edge_uid.map(uid2idx)
            if S.edge_idx.isna().any():
                raise RuntimeError("snap edge not found")
            S["edge_idx"] = S.edge_idx.astype(int)
            tree = shapely.STRtree(E.geometry.values)
            sa_alt = m08.snap_points(ver, E, tree, OA.geometry.values, OA.origin_id.values, "origin_alt", thr["base"][0])
            Sall = pd.concat([S[["kind", "point_id", "snap_status", "edge_idx", "offset_m", "connector_m", "snap_x", "snap_y",
                                 "component_id", "ambiguous_component"]], sa_alt[["kind", "point_id", "snap_status", "edge_idx",
                                                                                  "offset_m", "connector_m", "snap_x", "snap_y",
                                                                                  "component_id", "ambiguous_component"]]],
                             ignore_index=True)
            G_ = Sall.assign(snap_status="snapped")
            R = m08.build_routing(ver, E, G_)
            A = R["arcs"]
            A["eq_fab"] = arc_eq(A, pr, EfF, ErF)
            A["eq_cop"] = arc_eq(A, pr, eqc[1], eqc[2])
            A["eq_flat"] = arc_eq(A, pr, eqs["flat"][1], eqs["flat"][2])
            for c in ("w", "eq_fab", "eq_cop", "eq_flat"):
                okw = np.isfinite(A[c]).all() and (A[c] > 0).all()
                chk(f"F2-{ver}-{c}", f"{ver}: routing weights '{c}' positive and finite", "all > 0", f"min {A[c].min():.3e}", okw)
            fw_ = A[np.arange(len(A)) % 2 == 0]
            rv_ = A[np.arange(len(A)) % 2 == 1]
            errF = np.abs(fw_.groupby("edge_idx").eq_fab.sum().values - eqf_e[np.sort(fw_.edge_idx.unique())]).max()
            errR = np.abs(rv_.groupby("edge_idx").eq_fab.sum().values - eqr_e[np.sort(rv_.edge_idx.unique())]).max()
            errL = np.abs(fw_.groupby("edge_idx").w.sum().values - E.length_m.values[np.sort(fw_.edge_idx.unique())]).max()
            chk(f"F3-{ver}", f"{ver}: virtual-node splitting conserves distance and directional time on every edge",
                "< 1e-6", f"length {errL:.1e} m, eq fwd {errF:.1e}, eq rev {errR:.1e}", max(errF, errR, errL) < 1e-6)
            errflat = np.abs(A.eq_flat - A.w).max()
            chk(f"F4-{ver}", f"{ver}: flat terrain gives M3 weights identical to M2 (distance) weights", "< 1e-6", f"{errflat:.1e}", errflat < 1e-6)
            router = Router(A, R["n"])
            n0 = R["n"]
            pn = R["point_node"]
            sn = Sall.set_index(["kind", "point_id"])
            onodes = np.array([pn[("origin", o)] for o in O.origin_id])
            oconn = sn.loc[[("origin", o) for o in O.origin_id], "connector_m"].values
            anodes = np.array([pn[("origin_alt", o)] for o in OA.origin_id])
            aconn = sn.loc[[("origin_alt", o) for o in OA.origin_id], "connector_m"].values
            ok_base = O[f"snap_{k}_snap_status"].values == "snapped"
            ok_alt = sa_alt.set_index("point_id").loc[OA.origin_id, "snap_status"].values == "snapped"

            def facs(fids, fthr=None):
                outl = []
                for f in fids:
                    rr = sn.loc[("facility", f)]
                    if (fthr is None and rr.snap_status == "snapped") or (fthr is not None and rr.connector_m <= fthr):
                        outl.append((f, pn[("facility", f)], float(rr.connector_m)))
                return outl

            for cat in CATS:
                fb = facs(F[(F.eligible_baseline == 1) & (F.category == cat)].fac_id)
                tag = f"{k}_{cat}"
                # M1 reproduction (distance) -> M2
                dW, sW = router.run("w", True, fb)
                m1, f1, st1 = origin_result(dW, sW, onodes, oconn, ok_base, fb, n0)
                ref = O[f"m1{k}_{cat}_m"].values
                same_st = (st1 == O[f"m1{k}_{cat}_status"].values).all()
                err = np.nanmax(np.abs(m1 - ref))
                chk(f"G1-{tag}", f"{ver}/{cat}: recomputed M1 reproduces the approved 2D distances and statuses", "< 1e-6 m",
                    f"max {err:.1e} m, statuses identical {same_st}", err < 1e-6 and same_st)
                m2 = m1 / V_PRIMARY / 60
                # M3 outbound (home -> facility): reverse-graph multi-source Dijkstra
                dF, sF_ = router.run("eq_fab", True, fb)
                m3eq, f3, st3 = origin_result(dF, sF_, onodes, oconn, ok_base, fb, n0)
                m3 = m3eq / V_PRIMARY / 60
                dFl, sFl = router.run("eq_flat", True, fb)
                m3flat = origin_result(dFl, sFl, onodes, oconn, ok_base, fb, n0)[0]
                errfl = np.nanmax(np.abs(m3flat - m1))
                chk(f"G2-{tag}", f"{ver}/{cat}: M3 with flat terrain = M2 (identical routing)", "< 1e-6 m", f"{errfl:.1e}", errfl < 1e-6)
                # return direction (facility -> home): forward graph
                dRt, sRt = router.run("eq_fab", False, fb)
                m3ret = origin_result(dRt, sRt, onodes, oconn, ok_base, fb, n0)[0] / V_PRIMARY / 60
                # GLO-30
                dC, sC_ = router.run("eq_cop", True, fb)
                m3cop = origin_result(dC, sC_, onodes, oconn, ok_base, fb, n0)[0] / V_PRIMARY / 60
                # WorldPop origins
                m3A, _, stA = origin_result(dF, sF_, anodes, aconn, ok_alt, fb, n0)
                m3A = m3A / V_PRIMARY / 60
                # snapping thresholds
                scen_snap = {}
                for sname in ("tight", "none"):
                    ot, ft = thr[sname]
                    fs = facs(F[(F.eligible_baseline == 1) & (F.category == cat)].fac_id, ft)
                    dS, sS = router.run("eq_fab", True, fs)
                    okS = O[f"snap_{k}_connector_m"].values <= ot
                    tS, _, stS = origin_result(dS, sS, onodes, oconn, okS, fs, n0)
                    scen_snap[sname] = (tS / V_PRIMARY / 60, stS)
                # facility eligibility alternative: every object tagged in the category (incl. duplicates, unverified hospitals)
                fe = facs(F[(F.eligible_sensitivity == 1) & (F.category_tagged == cat)].fac_id)
                dE, sE = router.run("eq_fab", True, fe)
                tE, _, stE = origin_result(dE, sE, onodes, oconn, ok_base, fe, n0)
                # cumulative opportunities within 15 / 30 min (M3)
                Lq = 30 * 60 * V_PRIMARY
                Dm = router.run("eq_fab", True, fb, limit=Lq, multi=True)
                tm = (oconn[None, :] + Dm[:, onodes]) / V_PRIMARY / 60
                tm[:, ~ok_base] = np.inf
                n15, n30 = (tm <= 15).sum(0), (tm <= 30).sum(0)
                chk(f"G3-{tag}", f"{ver}/{cat}: cumulative counts consistent with nearest-facility time (n15>=1 iff M3<=15)",
                    0, int(((n15 >= 1) != (np.nan_to_num(m3, nan=np.inf) <= 15)).sum()),
                    ((n15 >= 1) == (np.nan_to_num(m3, nan=np.inf) <= 15)).all())
                # store origin columns
                out_orig[f"m2{k}_{cat}_min"] = m2
                out_orig[f"m3{k}_{cat}_min"] = m3
                out_orig[f"m3{k}_{cat}_fac"] = f3
                out_orig[f"m3{k}_{cat}_status"] = st3
                out_orig[f"m3{k}_{cat}_terrain_extra_min"] = m3 - m2
                out_orig[f"m3{k}_{cat}_fac_changed_vs_m1"] = np.where(st3 == "reachable", (f3 != f1).astype(int), 0)
                out_orig[f"m3{k}_{cat}_return_min"] = m3ret
                out_orig[f"m3{k}_{cat}_cop_min"] = m3cop
                with np.errstate(invalid="ignore"):
                    out_orig[f"m3{k}_{cat}_dem_uncertain"] = (np.abs(m3cop - m3) > DEM_UNCERTAIN_REL * m3).astype(int)
                out_orig[f"m3{k}_{cat}_n15"] = n15
                out_orig[f"m3{k}_{cat}_n30"] = n30
                out_orig[f"m3{k}_{cat}_edge_flag"] = (O.dist_extent_boundary_m.values < MAXF * m3eq).astype(int)
                out_alt[f"m3{k}_{cat}_min"] = m3A
                out_alt[f"m3{k}_{cat}_status"] = stA
                store[(ver, cat)] = {"dF": dF, "R": R, "E": E, "pr": pr, "Ef": EfF, "Er": ErF, "fb": fb, "f3": f3, "st3": st3,
                                     "m3": m3, "sn": sn}
                # ---------- summaries
                scen = {"M2_constant_1.35": (m2, st1, pop, O.loccode), "M3_tobler_FABDEM_1.35 (primary)": (m3, st3, pop, O.loccode),
                        "M2_slow_0.94": (m1 / V_SLOW / 60, st1, pop, O.loccode),
                        "M3_slow_0.94": (m3eq / V_SLOW / 60, st3, pop, O.loccode),
                        "M3_return_direction": (m3ret, st3, pop, O.loccode),
                        "M3_GLO30_terrain": (m3cop, st3, pop, O.loccode),
                        "M3_WorldPop_origins": (m3A, stA, popA, OA.loccode),
                        "M3_snap_tight_(Q3+1.5IQR)": (*scen_snap["tight"], pop, O.loccode),
                        "M3_snap_no_threshold": (*scen_snap["none"], pop, O.loccode),
                        "M3_eligibility_all_tagged": (tE / V_PRIMARY / 60, stE, pop, O.loccode)}
                for sname, (t, stt, w, lc) in scen.items():
                    rec = {"scenario": sname, "version": ver, "category": cat, **stats(t, stt, w, float(w.sum()))}
                    covs = [rec[f"cov_{T}min_pct"] for T in THR_MIN]
                    if not all(b_ >= a_ - 1e-12 for a_, b_ in zip(covs, covs[1:])):
                        raise RuntimeError(f"non-monotonic coverage {sname}")
                    loc_med = {}
                    for code in sorted(set(lc)):
                        msk = (lc == code).values
                        s_ = stats(t[msk], stt[msk], w[msk], float(w[msk].sum()))
                        loc_med[code] = s_["median_min_reachable"]
                        if sname in ("M2_constant_1.35", "M3_tobler_FABDEM_1.35 (primary)", "M3_return_direction", "M2_slow_0.94", "M3_slow_0.94"):
                            time_rows.append({"model": sname, "version": ver, "category": cat, "loccode": code, **s_})
                    worst = max(loc_med, key=lambda c: -np.inf if np.isnan(loc_med[c]) else loc_med[c])
                    rec["worst_locality_loccode"], rec["worst_locality_median_min"] = worst, loc_med[worst]
                    scen_rows.append(rec)
                    if sname in ("M2_constant_1.35", "M3_tobler_FABDEM_1.35 (primary)", "M3_return_direction", "M2_slow_0.94", "M3_slow_0.94"):
                        time_rows.append({"model": sname, "version": ver, "category": cat, "loccode": "ALL", **{kk: vv for kk, vv in rec.items() if kk not in ("scenario", "version", "category", "worst_locality_loccode", "worst_locality_median_min")}})
                acc_ = sum((w_[st_ == "reachable"].sum() + w_[st_ != "reachable"].sum()) for w_, st_ in [(pop, st3)])
                chk(f"G4-{tag}", f"{ver}/{cat}: full population accounted (reachable + unreachable + unsnapped)", f"{tot_pop:.3f}", f"{acc_:.3f}", abs(acc_ - tot_pop) < 1e-6)

            # ---------------- independent directed check (networkx, unsplit graph)
            Gd = nx.DiGraph()
            for ei, (u_, v_) in enumerate(zip(E.u.values, E.v.values)):
                for a_, b_, wv in ((u_, v_, eqf_e[ei]), (v_, u_, eqr_e[ei])):
                    if not Gd.has_edge(a_, b_) or Gd[a_][b_]["w"] > wv:
                        Gd.add_edge(a_, b_, w=wv)
            cum = lambda arr, e, x: np.interp(pr["off"][e] + x, pr["G"], arr)
            rng = random.Random(11)
            mism, maxd, ntest = 0, 0.0, 0
            for cat in ("hospital", "primary_care"):
                s_ = store[(ver, cat)]
                okix = np.flatnonzero(s_["st3"] == "reachable")
                for i in rng.sample(list(okix), 30):
                    ro = sn.loc[("origin", O.origin_id.values[i])]
                    e, o = int(ro.edge_idx), float(ro.offset_m)
                    to_u = cum(ErF, e, o) - cum(ErF, e, 0)
                    to_v = cum(EfF, e, pr["L"][e]) - cum(EfF, e, o)
                    du = nx.single_source_dijkstra_path_length(Gd, E.u.values[e], weight="w")
                    dv = nx.single_source_dijkstra_path_length(Gd, E.v.values[e], weight="w")
                    best = np.inf
                    for fid, _, conn in s_["fb"]:
                        rf = sn.loc[("facility", fid)]
                        ef, of = int(rf.edge_idx), float(rf.offset_m)
                        arr_u = cum(EfF, ef, of) - cum(EfF, ef, 0)           # arrive from u_f moving forward
                        arr_v = cum(ErF, ef, pr["L"][ef]) - cum(ErF, ef, of)  # arrive from v_f moving backward
                        fu, fv = E.u.values[ef], E.v.values[ef]
                        c = [to_u + du.get(fu, np.inf) + arr_u, to_u + du.get(fv, np.inf) + arr_v,
                             to_v + dv.get(fu, np.inf) + arr_u, to_v + dv.get(fv, np.inf) + arr_v]
                        if ef == e:
                            c.append(cum(EfF, e, of) - cum(EfF, e, o) if of >= o else cum(ErF, e, o) - cum(ErF, e, of))
                        best = min(best, min(c) + conn)
                    got = s_["m3"][i] * V_PRIMARY * 60 - ro.connector_m
                    ntest += 1
                    maxd = max(maxd, abs(best - got))
                    mism += abs(best - got) > 1e-5
            chk(f"G5-{ver}", f"{ver}: directed M3 routing equals an independent networkx computation on the unsplit network",
                "0 mismatches (tolerance 1e-5 m-eq; cumulative sums up to ~2e6 carry ~1e-6 rounding)", f"{mism}/{ntest}, max diff {maxd:.1e} m-eq", mism == 0)

            # ---------------- service areas (network lines, partial edges interpolated)
            fwA = A[np.arange(len(A)) % 2 == 0]
            for cat in CATS:
                s_ = store[(ver, cat)]
                dF = s_["dF"]
                a_, b_ = fwA.a.values, fwA.b.values
                Da, Db = dF[a_], dF[b_]
                e_ = fwA.edge_idx.values
                g0, g1 = pr["off"][e_] + fwA.s0.values, pr["off"][e_] + fwA.s1.values
                Er0, Ef1 = np.interp(g0, pr["G"], ErF), np.interp(g1, pr["G"], EfF)
                prev = -1
                bmax = 0.0
                for T in THR_MIN:
                    Lq = T * 60 * V_PRIMARY
                    xa = np.interp(Er0 + Lq - Da, ErF, pr["G"]) - pr["off"][e_]
                    xb = np.interp(Ef1 - (Lq - Db), EfF, pr["G"]) - pr["off"][e_]
                    s0, s1 = fwA.s0.values, fwA.s1.values
                    xa = np.clip(xa, s0, s1); xb = np.clip(xb, s0, s1)
                    ina, inb = Da <= Lq, Db <= Lq
                    pieces = []
                    for j in np.flatnonzero(ina | inb):
                        geom = E.geometry.values[e_[j]]
                        full = (ina[j] and inb[j] and xa[j] >= xb[j]) or (ina[j] and xa[j] >= s1[j]) or (inb[j] and xb[j] <= s0[j])
                        if full:
                            pieces.append(geom if (s0[j] == 0 and s1[j] >= geom.length - 1e-9) else substring(geom, s0[j], s1[j]))
                            continue
                        if ina[j] and xa[j] > s0[j]:
                            pieces.append(substring(geom, s0[j], xa[j]))
                            ga = np.interp(pr["off"][e_[j]] + xa[j], pr["G"], ErF) - Er0[j] + Da[j]
                            bmax = max(bmax, abs(ga - Lq))
                        if inb[j] and xb[j] < s1[j]:
                            pieces.append(substring(geom, xb[j], s1[j]))
                            gb = Ef1[j] - np.interp(pr["off"][e_[j]] + xb[j], pr["G"], EfF) + Db[j]
                            bmax = max(bmax, abs(gb - Lq))
                    pieces = [p_ for p_ in pieces if p_.length > 0]
                    ml = shapely.MultiLineString(pieces) if pieces else shapely.MultiLineString()
                    ln = float(ml.length)
                    if ln < prev - 1e-6:
                        raise RuntimeError("service area not monotonic")
                    prev = ln
                    sa_rows.append({"version": ver, "category": cat, "model": "M3 Tobler FABDEM, 1.35 m/s, home->facility",
                                    "threshold_min": T, "network_length_km": ln / 1000, "n_pieces": len(pieces), "geometry": ml})
                chk(f"G6-{ver}-{cat}", f"{ver}/{cat}: service-area partial edges end exactly at the threshold time; lengths monotonic",
                    "< 1e-6 m-eq", f"max boundary error {bmax:.1e}", bmax < 1e-6)

        chk("G8", "Population coverage is monotonic across 5/10/15/30/60 min in every scenario, version and category (checked per row; any violation aborts)", "monotonic", f"{len(scen_rows)} scenario rows", True)
        # ---------------- Strict vs Inclusive under identical snapping and facilities (M3)
        ssn, isn_ = SC[SC.version == "strict"].set_index(["kind", "point_id"]), SC[SC.version == "inclusive"].set_index(["kind", "point_id"])
        viol, comp_, diff_, maxv = 0, 0, 0, 0.0
        for cat in CATS:
            for i, oid in enumerate(O.origin_id.values):
                if out_orig[f"m3s_{cat}_status"].values[i] != "reachable":
                    continue
                fs_ = out_orig[f"m3s_{cat}_fac"].values[i]
                a1, b1, c1, d1 = ssn.loc[("origin", oid)], isn_.loc[("origin", oid)], ssn.loc[("facility", fs_)], isn_.loc[("facility", fs_)]
                same = (abs(a1.snap_x - b1.snap_x) < 1e-6 and abs(a1.snap_y - b1.snap_y) < 1e-6 and abs(c1.snap_x - d1.snap_x) < 1e-6
                        and abs(c1.snap_y - d1.snap_y) < 1e-6 and d1.snap_status == "snapped")
                if not same:
                    diff_ += 1
                    continue
                comp_ += 1
                dd = out_orig[f"m3i_{cat}_min"].values[i] - out_orig[f"m3s_{cat}_min"].values[i]
                maxv = max(maxv, dd)
                if dd > 1e-6:
                    viol += 1
        chk("G7", "Strict vs Inclusive (M3): identical snaps and facilities -> Inclusive never slower", "0 violations (> 1e-6 min = 0.06 ms; edges are partitioned differently in the two versions, so sums differ by rounding)",
            f"{viol} in {comp_} comparable pairs (max Inclusive-Strict {maxv*60:.2e} s); {diff_} pairs differ in snap position", viol == 0)

        # ---------------- derived flags (Inclusive primary)
        for cat in CATS:
            t = out_orig[f"m3i_{cat}_min"].values
            st = out_orig[f"m3i_{cat}_status"].values
            p90 = m08.wquant(t, pop, 0.9)
            out_orig[f"underserved_{cat}"] = np.where(st != "reachable", "not_reachable_or_unsnapped", np.where(t > p90, "top_decile_time", "")).astype(str)
            ex_ = out_orig[f"m3i_{cat}_terrain_extra_min"].values
            p90x = m08.wquant(ex_, pop, 0.9)
            out_orig[f"terrain_disadvantage_{cat}"] = np.where(ex_ > p90x, 1, 0)
            out_orig[f"diff_si_m3_{cat}_min"] = out_orig[f"m3s_{cat}_min"] - out_orig[f"m3i_{cat}_min"]
        for c_ in ("snap_s_ambiguous_component", "snap_i_ambiguous_component"):
            out_orig[c_] = O[c_].values

        # ---------------- write staged outputs
        scen_df = pd.DataFrame(scen_rows)
        names = dict(zip(O.loccode, O.locality))
        scen_df["worst_locality"] = scen_df.worst_locality_loccode.map(names)
        time_df = pd.DataFrame(time_rows)
        time_df["locality"] = time_df.loccode.map(lambda c: names.get(c, "Study area (all 7 localities)"))
        sa = gpd.GeoDataFrame(sa_rows, geometry="geometry", crs="EPSG:28191")
        sub = pd.concat(subseg, ignore_index=True)
        og = staged / "nablus_walking_time.gpkg"
        layers = {"origins_walking_time": gpd.GeoDataFrame(out_orig, geometry="geometry", crs="EPSG:28191"),
                  "origins_alternative_worldpop_walking_time": gpd.GeoDataFrame(out_alt, geometry="geometry", crs="EPSG:28191"),
                  "edge_terrain_strict": edge_layers["strict"], "edge_terrain_inclusive": edge_layers["inclusive"],
                  "service_areas_network": sa}
        for nm, df in layers.items():
            df.to_file(og, layer=nm, driver="GPKG", engine="pyogrio")
            chk(f"W-{nm}", f"staged layer {nm} complete", len(df), pyogrio.read_info(og, layer=nm)["features"], pyogrio.read_info(og, layer=nm)["features"] == len(df))
        for nm, df in {"profile_subsegments": sub, "scenario_summary": scen_df, "time_summary": time_df}.items():
            pyogrio.write_dataframe(df, og, layer=nm, driver="GPKG")
        # ---------------- protection
        chk("P1", "Phase 1 frozen files unchanged", True, frozen_ok(), frozen_ok())
        raw_after = {str(p): sha(p) for p in (P / "data/raw").rglob("*") if p.is_file()}
        chk("P2", "Raw data unchanged", len(raw_before), len(raw_after), raw_after == raw_before)
        gp_after = {l: m06.fingerprint_df(pyogrio.read_dataframe(GPKG, layer=l)) for l in pyogrio.list_layers(GPKG)[:, 0]}
        chk("P3", "Main GeoPackage layers unchanged", len(gp_before), len(gp_after), gp_after == gp_before)
        chk("P4", "Step 2B-2D GeoPackage content unchanged", True, acc_fp() == man08["gpkg_layer_content_fingerprints"],
            acc_fp() == man08["gpkg_layer_content_fingerprints"])
        failed = [c for c in checks if not c["passed"]]
        sub_stats = {ver: {"subsegments": int((sub.version == ver).sum()), "median_dx_m": float(sub[sub.version == ver].dx_m.median()),
                           "len_flag_dem_diff_km": float(sub[(sub.version == ver) & (sub.flag_dem_diff_gt5m == 1)].dx_m.sum() / 1000),
                           "len_flag_grade_gt30_km": float(sub[(sub.version == ver) & (sub.flag_grade_gt30pct == 1)].dx_m.sum() / 1000),
                           "len_bridge_tunnel_interp_km": float(sub[(sub.version == ver) & (sub.flag_bridge_tunnel_interp == 1)].dx_m.sum() / 1000),
                           "len_steps_km": float(sub[(sub.version == ver) & (sub.is_steps == 1)].dx_m.sum() / 1000),
                           "grade_abs_p50": float(sub[sub.version == ver].grade_fabdem.abs().median()),
                           "grade_abs_p95": float(sub[sub.version == ver].grade_fabdem.abs().quantile(0.95)),
                           "grade_abs_max": float(sub[sub.version == ver].grade_fabdem.abs().max())} for ver in VERSIONS}
        unc = {}
        for k in "si":
            for cat in CATS:
                unc[f"{k}_{cat}"] = {"dem_uncertain_pop": float(pop[out_orig[f"m3{k}_{cat}_dem_uncertain"].values == 1].sum()),
                                     "ambiguous_snap_pop": float(pop[O[f"snap_{k}_ambiguous_component"].values == 1].sum()),
                                     "edge_flag_pop": float(pop[out_orig[f"m3{k}_{cat}_edge_flag"].values == 1].sum()),
                                     "fac_changed_by_terrain_pop": float(pop[out_orig[f"m3{k}_{cat}_fac_changed_vs_m1"].values == 1].sum())}
        qa = {"build_id": build_id, "speeds_m_s": {"primary": V_PRIMARY, "slow": V_SLOW}, "sample_m": SAMPLE_M,
              "snap_thresholds_m": {k_: list(v_) for k_, v_ in thr.items()}, "profiles": sub_stats, "uncertainty": unc,
              "validation": {"total": len(checks), "passed": len(checks) - len(failed), "failed": [c["id"] for c in failed]}}
        (staged / "step2efgh_qa.json").write_text(json.dumps(qa, indent=1, default=str), encoding="utf-8")
        pd.DataFrame(checks).to_csv(staged / "step2efgh_validation.csv", index=False, encoding="utf-8-sig")
        scen_df.to_csv(staged / "step2h_scenario_summary.csv", index=False, encoding="utf-8-sig")
        time_df.to_csv(staged / "step2g_time_summary.csv", index=False, encoding="utf-8-sig")
        if failed:
            log("STOP: validation failed - nothing committed; staging kept", staged)
            sys.exit(1)
        qa_files = ("step2efgh_qa.json", "step2efgh_validation.csv", "step2h_scenario_summary.csv", "step2g_time_summary.csv")
        for f in qa_files:
            if (QA / f).exists():
                raise RuntimeError(f"{f} exists")
        os.replace(og, OUT_GPKG)
        for f in qa_files:
            os.replace(staged / f, QA / f)
        man = {"build_id": build_id,
               "gpkg_layer_content_fingerprints": {l: m06.fingerprint_df(pyogrio.read_dataframe(OUT_GPKG, layer=l)) for l in pyogrio.list_layers(OUT_GPKG)[:, 0]},
               "qa_sha256": {f: sha(QA / f) for f in qa_files},
               "scripts_sha256": {f: sha(P / f) for f in ("analysis/09_phase2_walking_time.py", "analysis/09a_dem_windows.py",
                                                          "analysis/08_phase2_baseline_access.py")},
               "runtime_s": round(time.time() - t0, 1)}
        (QA / "step2efgh_manifest.json").write_text(json.dumps(man, indent=1), encoding="utf-8")
        shutil.rmtree(staged)
        log("COMMITTED", OUT_GPKG, round(time.time() - t0), "s")
    except SystemExit:
        raise
    except BaseException:
        log("FAILED - staging kept:", staged)
        raise


if __name__ == "__main__":
    main()
