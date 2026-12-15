"""
Calculation engine of the Nablus healthcare-accessibility MCP server (READ-ONLY).

Reuses the validated Phase 2 code and data - nothing is recomputed from raw data and nothing is written:
  * analysis/08_phase2_baseline_access.py : load_edges, snap_points (thresholds of Step 2C), build_routing (virtual-node
    edge splitting with length conservation), transformer (explicit "Palestine 1923 to WGS 84 (1)")
  * analysis/09_phase2_walking_time.py    : arc_eq (directional equivalent-length weights), Router (graph arrays)
  * data/processed/phase2/nablus_walking_time.gpkg : profile_subsegments (FABDEM Tobler equivalent lengths per ~10 m
    subsegment and direction) -> directional slope handling for ANY user location without re-reading the DEM
  * data/processed/phase2/nablus_accessibility.gpkg : facility classes, facility + origin snap positions, origins
  * data/processed/pcbs/* (analysis/11_import_pcbs.py), data/processed/nablus_health.gpkg (localities, extent)
Spatial measurement in EPSG:28191; GeoJSON interchange in EPSG:4326 (lon, lat).
"""
from __future__ import annotations

import importlib.util
import json
import math
import re
import threading
import unicodedata
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
import pyogrio
import shapely
from scipy import sparse
from scipy.sparse.csgraph import dijkstra
from shapely.geometry import mapping, shape
from shapely.ops import substring

P = Path(__file__).resolve().parents[1]
MAIN = P / "data/processed/nablus_health.gpkg"
ACC = P / "data/processed/phase2/nablus_accessibility.gpkg"
WT = P / "data/processed/phase2/nablus_walking_time.gpkg"
PCBS_CSV = P / "data/processed/pcbs/pcbs_nablus_locality_population_2017_2021.csv"
CROSSWALK = P / "data/processed/pcbs/locality_crosswalk.csv"
QA_2BCD = P / "data/processed/qa/step2bcd_qa.json"

CATEGORIES = ("hospital", "primary_care", "pharmacy", "dentist")
VERSIONS = ("strict", "inclusive")
V_PRIMARY, V_SLOW = 1.35, 0.94
SPEED_MIN, SPEED_MAX = 0.3, 2.5
DUNAM_M2 = 1000.0
EPS_W = 1e-9
OSM_SNAPSHOT = "OSM snapshot 2026-12-13 (network: Step 5 extract; facilities: 10:40:48Z Step 4 + 15:42:20Z Step 2A margin)"
POP_REF = "PCBS 2020 locality projections (official), distributed with GHS-POP R2023A 2020 grid cells"
NETWORK_NOTE = {"strict": "Strict: only ways explicitly walkable in OSM (draft-3.1 rules)",
                "inclusive": "Inclusive: Strict + ways with uncertain pedestrian access (draft-3.1 rules)"}
MODELS = ("straight", "network_distance", "walk_constant", "walk_terrain")
COMMON_LIMITS = [
    "Population reference year is 2020 (PCBS projections); network and facilities are 2026-12-13 OSM snapshots.",
    "Facility existence comes from OSM; operating status is unknown; counts are not capacity.",
    "Connectors between a location and the network are assumed straight, flat walking links.",
    "Modeled accessibility does not establish actual safety, legal access, movement restrictions or current service availability.",
]

_AR_ALIASES = {
    "hospital": ["hospital", "hospitals", "مستشفى", "مستشفيات", "المستشفى", "مشفى"],
    "primary_care": ["primary_care", "primary care", "clinic", "clinics", "doctors", "health centre", "health center",
                     "عيادة", "عيادات", "مركز صحي", "مراكز صحية", "رعاية أولية", "الرعاية الأولية", "مركز رعاية أولية"],
    "pharmacy": ["pharmacy", "pharmacies", "صيدلية", "صيدليات", "الصيدلية"],
    "dentist": ["dentist", "dentists", "dental", "طبيب أسنان", "أسنان", "عيادة أسنان"],
}


class ToolError(ValueError):
    """Input or coverage problem reported to the client as a structured error (never a made-up answer)."""

    def __init__(self, code: str, message: str, **details):
        super().__init__(message)
        self.code, self.details = code, details


def _load(name, file):
    spec = importlib.util.spec_from_file_location(name, P / "analysis" / file)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


m08 = _load("m08_engine", "08_phase2_baseline_access.py")
m09 = _load("m09_engine", "09_phase2_walking_time.py")
T4326_28 = m08.transformer("EPSG:4326", "EPSG:28191")
T28_4326 = m08.transformer("EPSG:28191", "EPSG:4326")


def to28(g):
    return shapely.transform(g, lambda x, y: T4326_28.transform(x, y), interleaved=False)


def to4326(g):
    return shapely.transform(g, lambda x, y: T28_4326.transform(x, y), interleaved=False)


def gj(g, ndigits=7):
    """EPSG:28191 geometry -> GeoJSON geometry dict in EPSG:4326 (coordinates rounded, topology untouched)."""
    g4 = to4326(g)
    return mapping(shapely.transform(g4, lambda c: np.round(c, ndigits)))


def norm_text(s: str) -> str:
    s = unicodedata.normalize("NFC", str(s)).lower().strip()
    s = re.sub("[ً-ْـ]", "", s)
    s = re.sub("[أإآ]", "ا", s)
    return re.sub(r"[\s'’`_\-()]+", " ", s).strip()


def resolve_category(cat: str) -> str:
    c = norm_text(cat)
    for k, al in _AR_ALIASES.items():
        if c in [norm_text(a) for a in al]:
            return k
    raise ToolError("unsupported_category", f"Category '{cat}' is not one of the modeled categories {list(CATEGORIES)}.",
                    supported=list(CATEGORIES), mapped_search=Engine.get().keyword_search(cat))


class Engine:
    _inst = None
    _lock = threading.Lock()

    @classmethod
    def get(cls) -> "Engine":
        with cls._lock:
            if cls._inst is None:
                cls._inst = Engine()
            return cls._inst

    # ------------------------------------------------------------------ data (read-only)
    def __init__(self):
        self.loc = pyogrio.read_dataframe(MAIN, layer="localities")[["LOCCODE", "NAMEEN", "NAMEAR", "geometry"]]
        self.study = pyogrio.read_dataframe(MAIN, layer="study_area").geometry.union_all()
        self.extent = pyogrio.read_dataframe(MAIN, layer="network_extent").geometry.union_all()
        F = pyogrio.read_dataframe(ACC, layer="facilities_phase2")
        lj = shapely.STRtree(self.loc.geometry.values)
        li = [lj.query(p, predicate="within") for p in F.geometry.values]
        F["loccode"] = [self.loc.LOCCODE.values[i[0]] if len(i) else None for i in li]
        F["locality"] = [self.loc.NAMEEN.values[i[0]] if len(i) else "outside the 7 study localities" for i in li]
        self.F = F
        self.SC = pyogrio.read_dataframe(ACC, layer="snap_connectors", read_geometry=False)
        O = pyogrio.read_dataframe(ACC, layer="population_origins")
        W = pyogrio.read_dataframe(WT, layer="origins_walking_time", read_geometry=False)
        self.O = O.merge(W[[c for c in W.columns if c.startswith(("m2", "m3")) or c == "origin_id"]], on="origin_id", how="left")
        self.pcbs = pd.read_csv(PCBS_CSV, dtype={"pcbs_code": str, "loccode": str})
        self.cw = pd.read_csv(CROSSWALK, dtype={"pcbs_code": str, "loccode": str})
        qa = json.loads(QA_2BCD.read_text(encoding="utf-8"))
        self.thr_origin = qa["snapping"]["thresholds_m"]["origin"]
        self.thr_fac = qa["snapping"]["thresholds_m"]["facility"]
        self.nets = {}
        self.cache = {}
        self.lock = threading.RLock()
        self.tags = pyogrio.read_dataframe(MAIN, layer="health_facilities", read_geometry=False)[["fac_id", "name_raw", "tags_json"]]

    # ------------------------------------------------------------------ inputs
    def point(self, lon: float, lat: float):
        if not (math.isfinite(lon) and math.isfinite(lat)) or not (-180 <= lon <= 180 and -90 <= lat <= 90):
            raise ToolError("invalid_coordinates", "lon/lat must be finite WGS84 degrees (EPSG:4326).")
        p = to28(shapely.Point(lon, lat))
        warn = []
        if not self.extent.contains(p):
            d = self.extent.distance(p)
            raise ToolError("outside_coverage", f"The location is {d / 1000:.1f} km outside the modeled coverage "
                            "(Nablus study localities + 3 km buffer + 1 km network margin). No answer is computed.",
                            distance_to_coverage_km=round(d / 1000, 2))
        if not self.study.contains(p):
            warn.append("Location is outside the 7 study localities but inside the routing extent: results near the "
                        "extent boundary can be affected by edge effects.")
        return p, warn

    def polygon(self, geojson: dict):
        try:
            g = shape(geojson)
        except Exception as e:
            raise ToolError("invalid_geometry", f"Not a valid GeoJSON geometry: {e}")
        if g.geom_type not in ("Polygon", "MultiPolygon"):
            raise ToolError("invalid_geometry", f"Expected Polygon/MultiPolygon, got {g.geom_type}.")
        if not g.is_valid:
            raise ToolError("invalid_geometry", "Polygon is invalid: " + shapely.is_valid_reason(g) + ". It is not repaired automatically.")
        g28 = to28(g)
        if not g28.intersects(self.extent):
            raise ToolError("outside_coverage", "The polygon does not intersect the modeled coverage.")
        warn = [] if self.study.contains(g28) else ["Polygon extends outside the 7 study localities; population values exist only inside them."]
        return g28, warn

    def locality(self, q: str):
        qn = norm_text(q)
        digits = re.sub(r"\D", "", q)
        for r in self.loc.itertuples():
            if digits and (digits == r.LOCCODE or digits == r.LOCCODE[2:]):
                return r
        cand = [r for r in self.loc.itertuples() if qn and (qn == norm_text(r.NAMEEN) or qn == norm_text(r.NAMEAR))]
        if not cand:
            cand = [r for r in self.loc.itertuples() if qn and (qn in norm_text(r.NAMEEN) or qn in norm_text(r.NAMEAR))]
        if len(cand) == 1:
            return cand[0]
        if len(cand) > 1:
            raise ToolError("ambiguous_locality", f"'{q}' matches several localities.", matches=[c.NAMEEN for c in cand])
        raise ToolError("unknown_locality", f"'{q}' is not one of the 7 study localities (PCBS codes). PCBS does not publish "
                        "neighbourhood (e.g. Rafidia) populations; use a polygon for a grid-based estimate.",
                        localities=[{"loccode": r.LOCCODE, "name_en": r.NAMEEN, "name_ar": r.NAMEAR} for r in self.loc.itertuples()])

    def area(self, point=None, radius_m=None, polygon=None, locality=None):
        given = sum(x is not None for x in (point, polygon, locality))
        if given != 1:
            raise ToolError("invalid_parameters", "Give exactly one of: point (+radius_m), polygon, locality.")
        if point is not None:
            p, w = self.point(point["lon"], point["lat"])
            if radius_m is None or not (0 < radius_m <= 20000):
                raise ToolError("invalid_parameters", "radius_m must be in (0, 20000] for a point area.")
            return {"type": "point_radius", "geom": p.buffer(radius_m, 64), "point": p, "radius_m": radius_m, "warnings": w, "label": f"{radius_m:g} m around point"}
        if polygon is not None:
            g, w = self.polygon(polygon)
            return {"type": "polygon", "geom": g, "warnings": w, "label": f"user polygon ({g.area / DUNAM_M2:,.1f} dunam)"}
        r = self.locality(locality)
        return {"type": "locality", "geom": r.geometry, "loccode": r.LOCCODE, "warnings": [], "label": f"{r.NAMEEN} ({r.LOCCODE})"}

    def facilities(self, cat: str, eligibility: str = "baseline"):
        if eligibility == "baseline":
            return self.F[(self.F.eligible_baseline == 1) & (self.F.category == cat)]
        if eligibility == "all_tagged":
            return self.F[(self.F.eligible_sensitivity == 1) & (self.F.category_tagged == cat)]
        raise ToolError("invalid_parameters", "eligibility must be 'baseline' or 'all_tagged'.")

    def keyword_search(self, kw: str):
        k = norm_text(kw)
        hits = [r.fac_id for r in self.tags.itertuples() if k and (k in norm_text(r.tags_json) or k in norm_text(r.name_raw or ""))]
        return {"keyword": kw, "osm_objects_matching": hits,
                "note": "No mapped results in the acquired OSM data." if not hits else "Objects whose tags/names contain the keyword."}

    # ------------------------------------------------------------------ network (lazy, cached)
    def net(self, ver: str):
        if ver not in VERSIONS:
            raise ToolError("invalid_parameters", f"network_version must be one of {VERSIONS}.")
        with self.lock:
            if ver not in self.nets:
                self.nets[ver] = Net(self, ver)
            return self.nets[ver]


class Net:
    """One routing copy per network version: frozen Phase 1 edges split at facility snap positions."""

    def __init__(self, eng: Engine, ver: str):
        self.eng, self.ver = eng, ver
        E = m08.load_edges(ver)
        self.E = E
        self.tree = shapely.STRtree(E.geometry.values)
        uid2idx = dict(zip(E.physical_edge_uid, E.index))
        # ---- directional profile from the validated Step 2E table
        sub = pyogrio.read_dataframe(WT, layer="profile_subsegments", read_geometry=False)
        sub = sub[sub.version == ver].copy()
        sub["e"] = sub.physical_edge_uid.map(uid2idx).astype(int)
        sub = sub.sort_values(["e", "seq"])
        L = E.length_m.values
        off = np.r_[0.0, np.cumsum(L + 1.0)[:-1]]
        e = sub.e.values
        gs, ge = off[e] + sub.d0_m.values, off[e] + sub.d1_m.values
        last = np.r_[np.flatnonzero(np.diff(e)), len(e) - 1]
        self.pr = {"off": off}
        xp = np.concatenate([gs, ge[last]])
        order = np.argsort(xp, kind="stable")
        self.pr["G"] = xp[order]
        for key, col in (("Ef", "eq_fwd_m"), ("Er", "eq_rev_m"), ("Df", "dx_m")):
            c = np.cumsum(sub[col].values)
            excl = np.r_[0.0, c[:-1]]
            self.pr[key] = np.concatenate([excl, c[last]])[order]
        # ---- split graph at facility snap positions (all facilities usable in any scenario)
        S = eng.SC[(eng.SC.version == ver) & (eng.SC.kind == "facility")].copy()
        S["edge_idx"] = S.physical_edge_uid.map(uid2idx).astype(int)
        self.fsnap = S.set_index("point_id")
        R = m08.build_routing(ver, E, S)                                   # only snap_status == "snapped" split the edges
        A = R["arcs"]
        A["eq"] = m09.arc_eq(A, self.pr, self.pr["Ef"], self.pr["Er"])
        A["fwd"] = np.arange(len(A)) % 2 == 0                               # build_routing appends (forward, reverse) pairs
        self.A, self.n0, self.pn = A, R["n"], R["point_node"]
        self.router = m09.Router(A, R["n"])
        fw = A[np.arange(len(A)) % 2 == 0]
        k = off[fw.edge_idx.values] + fw.s0.values
        o = np.argsort(k)
        self.parts = {"key": k[o], "a": fw.a.values[o], "b": fw.b.values[o], "e": fw.edge_idx.values[o], "s0": fw.s0.values[o],
                      "s1": fw.s1.values[o]}
        self.mats = {}

    # ---- interpolation helpers (cumulative directional profile)
    def cum(self, key, e, x):
        return np.interp(self.pr["off"][e] + x, self.pr["G"], self.pr[key])

    def locate(self, e, o):
        """Part (a, b, s0, s1) of edge e containing offset o; costs to both part ends by weight."""
        e, o = np.atleast_1d(e).astype(int), np.atleast_1d(o).astype(float)
        i = np.searchsorted(self.parts["key"], self.pr["off"][e] + o, side="right") - 1
        s0, s1 = self.parts["s0"][i], self.parts["s1"][i]
        if not (self.parts["e"][i] == e).all():
            raise RuntimeError("part lookup failed")
        c = {"w": (self.cum("Df", e, o) - self.cum("Df", e, s0), self.cum("Df", e, s1) - self.cum("Df", e, o)),
             "eq": (self.cum("Er", e, o) - self.cum("Er", e, s0), self.cum("Ef", e, s1) - self.cum("Ef", e, o))}
        return self.parts["a"][i], self.parts["b"][i], s0, s1, c

    def snap(self, p, label="query"):
        s = m08.snap_points(self.ver, self.E, self.tree, np.array([p]), np.array([label]), "query", self.eng.thr_origin).iloc[0]
        return s

    def matrix(self, cat: str, eligibility: str, weight: str):
        """Per-facility home->facility costs to every node (reverse-graph Dijkstra from each facility leaf)."""
        key = (cat, eligibility, weight)
        with self.eng.lock:
            if key in self.mats:
                return self.mats[key]
            fac = self.eng.facilities(cat, eligibility)
            ok = [f for f in fac.fac_id if f in self.fsnap.index and self.fsnap.loc[f, "snap_status"] == "snapped"]
            facs = [(f, self.pn[("facility", f)], float(self.fsnap.loc[f, "connector_m"])) for f in ok]
            if not facs:
                self.mats[key] = None
                return None
            a, b, w = self.router.base(weight, True)
            n = self.n0 + len(facs)
            fa = np.arange(self.n0, n)
            fb = np.array([f[1] for f in facs])
            fw = np.array([f[2] for f in facs]) + EPS_W
            M = sparse.csr_matrix((np.r_[w, fw], (np.r_[a, fa], np.r_[b, fb])), shape=(n, n))
            D, Pr = dijkstra(M, directed=True, indices=fa, return_predecessors=True)
            D = D - EPS_W
            self.mats[key] = {"D": D, "Pr": Pr, "facs": facs, "fa": fa, "Dmin": D.min(0), "arg": D.argmin(0),
                              "unsnapped": [f for f in fac.fac_id if f not in ok]}
            return self.mats[key]

    def point_costs(self, snap_row, cat, eligibility, weight):
        m = self.matrix(cat, eligibility, weight)
        if m is None:
            return None, None
        a, b, s0, s1, c = self.locate(snap_row.edge_idx, snap_row.offset_m)
        ca, cb = c["w" if weight == "w" else "eq"]
        ta = ca[0] + m["D"][:, a[0]]
        tb = cb[0] + m["D"][:, b[0]]
        tot = float(snap_row.connector_m) + np.minimum(ta, tb)
        side = np.where(ta <= tb, a[0], b[0])
        return tot, {"side": side, "a": a[0], "b": b[0], "s0": s0[0], "s1": s1[0], "m": m}

    # ------------------------------------------------------------------ path tools (2026-12-15)
    # Paths are arc-row lists of self.A. Costs of a path are summed along ITS OWN arcs for both weights (w = network metres,
    # eq = directional Tobler equivalent metres), so different routes are compared with one common model.
    def best_rows(self, col, closed_edges=()):
        """Best arc row per (a, b) for weight col (same choice as Router.base: minimum weight), as sorted keys -> rows.
        closed_edges: physical edge indices excluded for a hypothetical scenario (a filtered COPY; shared data untouched)."""
        key = ("bestk", col)
        if not closed_edges:
            with self.eng.lock:
                if key in self.mats:
                    return self.mats[key]
        A = self.A
        idx = np.flatnonzero(~np.isin(A.edge_idx.values, list(closed_edges))) if closed_edges else np.arange(len(A))
        a, b, w = A.a.values[idx], A.b.values[idx], A[col].values[idx]
        order = np.lexsort((w, b, a))
        a, b = a[order], b[order]
        first = np.r_[True, (a[1:] != a[:-1]) | (b[1:] != b[:-1])]
        rows = idx[order][first]
        out = {"k": A.a.values[rows].astype(np.int64) * self._big + A.b.values[rows], "rows": rows,
               "a": A.a.values[rows], "b": A.b.values[rows], "w": A[col].values[rows]}
        if not closed_edges:
            with self.eng.lock:
                self.mats[key] = out
        return out

    @property
    def _big(self):
        return np.int64(self.n0 + 10)

    def rows_for(self, nodes, col, closed_edges=()):
        bk = self.best_rows(col, closed_edges)
        if len(nodes) < 2:
            return np.array([], dtype=int)
        n = np.asarray(nodes, dtype=np.int64)
        k = n[:-1] * self._big + n[1:]
        i = np.searchsorted(bk["k"], k)
        if not (i < len(bk["k"])).all() or not (bk["k"][i] == k).all():
            raise RuntimeError("path arc lookup failed")
        return bk["rows"][i]

    def start_part(self, snap_row):
        a, b, s0, s1, c = self.locate(snap_row.edge_idx, snap_row.offset_m)
        return {"e": int(snap_row.edge_idx), "o": float(snap_row.offset_m), "a": int(a[0]), "b": int(b[0]), "s0": float(s0[0]),
                "s1": float(s1[0]), "w": (float(c["w"][0][0]), float(c["w"][1][0])), "eq": (float(c["eq"][0][0]), float(c["eq"][1][0]))}

    def path_summary(self, snap_row, sp, side, rows, fac_id):
        """Costs of one path along its own arcs: network metres (w) and directional equivalent metres (eq)."""
        i = 0 if side == sp["a"] else 1
        fc = float(self.fsnap.loc[fac_id, "connector_m"])
        conn = float(snap_row.connector_m)
        w = conn + sp["w"][i] + float(self.A["w"].values[rows].sum()) + fc
        eq = conn + sp["eq"][i] + float(self.A["eq"].values[rows].sum()) + fc
        return {"fac_id": fac_id, "side": int(side), "rows": [int(r) for r in rows], "w_m": w, "eq_m": eq,
                "origin_connector_m": conn, "facility_connector_m": fc}

    def matrix_path(self, snap_row, info, fi, weight):
        """Path to facility index fi of a cached matrix (reverse Dijkstra predecessors), as arc rows + both costs."""
        m = info["m"]
        side = int(info["side"][fi])
        Pr, fn = m["Pr"][fi], m["fa"][fi]
        nodes, cur = [side], side
        for _ in range(500000):
            nxt = Pr[cur]
            if nxt < 0 or nxt == fn:
                break
            nodes.append(int(nxt))
            cur = nxt
        else:
            raise RuntimeError("path reconstruction did not terminate")
        col = "w" if weight == "w" else "eq"
        return self.path_summary(snap_row, self.start_part(snap_row), side, self.rows_for(nodes, col), m["facs"][fi][0])

    def od_path(self, snap_row, fac_id, weight, closed_edges=()):
        """Forward Dijkstra origin -> one facility, optionally with physical edges excluded (hypothetical closure, both
        directions). Builds a temporary graph; the cached network arrays are never modified. None if no path."""
        col = "w" if weight == "w" else "eq"
        if int(snap_row.edge_idx) in set(closed_edges):
            raise ValueError("origin snapped to a closed edge; re-snap first")
        if fac_id not in self.fsnap.index or self.fsnap.loc[fac_id, "snap_status"] != "snapped":
            return None
        bk = self.best_rows(col, tuple(closed_edges))
        sp = self.start_part(snap_row)
        O = self.n0
        n = self.n0 + 1
        M = sparse.csr_matrix((np.r_[bk["w"], sp[col][0] + EPS_W, sp[col][1] + EPS_W],
                               (np.r_[bk["a"], O, O], np.r_[bk["b"], sp["a"], sp["b"]])), shape=(n, n))
        D, Pr = dijkstra(M, directed=True, indices=O, return_predecessors=True)
        t = int(self.pn[("facility", fac_id)])
        if not np.isfinite(D[t]):
            return None
        nodes = [t]
        while nodes[-1] != O:
            nodes.append(int(Pr[nodes[-1]]))
            if nodes[-1] < 0:
                return None
        nodes = nodes[::-1][1:]                       # drop the virtual origin node
        side = nodes[0]
        return self.path_summary(snap_row, sp, side, self.rows_for(nodes, col, tuple(closed_edges)), fac_id)

    def path_pieces(self, p, snap_row, path):
        """EPSG:28191 geometry pieces of a path: origin connector, partial start edge, network arcs, facility connector."""
        sp = self.start_part(snap_row)
        geom = self.E.geometry.values[sp["e"]]
        o = sp["o"]
        pieces = [("origin_connector", shapely.LineString([p, (snap_row.snap_x, snap_row.snap_y)]))]
        if path["side"] == sp["a"]:
            seg = substring(geom, sp["s0"], o).reverse() if o > sp["s0"] else None
        else:
            seg = substring(geom, o, sp["s1"]) if sp["s1"] > o else None
        if seg is not None and seg.length > 0:
            pieces.append(("network", seg))
        A = self.A
        for r in path["rows"]:
            g = substring(self.E.geometry.values[int(A.edge_idx.values[r])], A.s0.values[r], A.s1.values[r])
            pieces.append(("network", g if A.fwd.values[r] else g.reverse()))
        fid = path["fac_id"]
        fs = self.fsnap.loc[fid]
        fpt = self.eng.F.set_index("fac_id").geometry[fid]
        pieces.append(("facility_connector", shapely.LineString([(fs.snap_x, fs.snap_y), (fpt.x, fpt.y)])))
        return pieces

    def path_edges(self, path, snap_row):
        """Physical edge indices a path uses (start edge included)."""
        return {int(snap_row.edge_idx)} | {int(e) for e in self.A.edge_idx.values[path["rows"]]}

    def segment_at(self, p, max_m=30.0):
        """Nearest physical walking edge to a clicked location (for hypothetical closures)."""
        i, d = self.tree.query_nearest(p, return_distance=True)
        e, d = int(i[0]), float(d[0])
        if d > max_m:
            raise ToolError("no_segment_near_click", f"No {self.ver} walking segment within {max_m:.0f} m of the clicked "
                            f"location (nearest {d:.0f} m). Click directly on a road/path.", distance_m=round(d, 1))
        return e, d

    def snap_excluding(self, p, closed_edges, label="query"):
        """Snap a location to the network while ignoring closed edges (temporary tree; shared data untouched)."""
        geoms = self.E.geometry.values.copy()
        for e in closed_edges:
            geoms[e] = shapely.Point(-1e7, -1e7)
        tree = shapely.STRtree(geoms)
        return m08.snap_points(self.ver, self.E, tree, np.array([p]), np.array([label]), "query", self.eng.thr_origin).iloc[0]

    def route(self, p, snap_row, fi, info, weight):
        """Route geometry (EPSG:28191 pieces) from the user location to facility index fi."""
        m = info["m"]
        node = int(info["side"][fi])
        e, o = int(snap_row.edge_idx), float(snap_row.offset_m)
        geom = self.E.geometry.values[e]
        pieces = [("origin_connector", shapely.LineString([p, (snap_row.snap_x, snap_row.snap_y)]))]
        if node == info["a"]:
            seg = substring(geom, info["s0"], o).reverse() if o > info["s0"] else None
        else:
            seg = substring(geom, o, info["s1"]) if info["s1"] > o else None
        if seg is not None and seg.length > 0:
            pieces.append(("network", seg))
        col = "w" if weight == "w" else "eq"
        with self.eng.lock:
            if ("best", col) not in self.mats:
                self.mats[("best", col)] = self.A.loc[self.A.groupby(["a", "b"])[col].idxmin()].set_index(["a", "b"])
        best = self.mats[("best", col)]
        Pr, fn = m["Pr"][fi], m["fa"][fi]
        cur = node
        for _ in range(500000):
            nxt = Pr[cur]
            if nxt < 0 or nxt == fn:
                break
            r = best.loc[(cur, nxt)]
            gpart = substring(self.E.geometry.values[int(r.edge_idx)], r.s0, r.s1)
            pieces.append(("network", gpart if r.fwd else gpart.reverse()))
            cur = nxt
        else:
            raise RuntimeError("route reconstruction did not terminate")
        fid = m["facs"][fi][0]
        fs = self.fsnap.loc[fid]
        fpt = self.eng.F.set_index("fac_id").geometry[fid]
        pieces.append(("facility_connector", shapely.LineString([(fs.snap_x, fs.snap_y), (fpt.x, fpt.y)])))
        return pieces
