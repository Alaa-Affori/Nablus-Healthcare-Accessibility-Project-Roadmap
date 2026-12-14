"""
Step 5b - Build the Strict and Inclusive WALKING networks (frozen pedestrian rules draft-3.1).

Inputs (read-only)
  data/raw/osm/2026-12-13/roads/highways_raw.osm            (checksum-verified)
  data/raw/osm/2026-12-13/road_context/response_raw.json     (checksum-verified; context only)
  data/processed/nablus_health.gpkg: study_area, study_area_buffer_3km, context_settlements
  analysis/05c_pedestrian_rules_assessment.py                (FROZEN rules; SHA-256 must match)

Method (summary - see docs/walk_network_methodology.md)
  * Graphs are built directly from the raw OSM XML with NetworkX (not ox.graph_from_xml).
  * Every consecutive node pair of an eligible way = one physical SEGMENT (seg_uid "<way>:<index>").
  * Segments are clipped EXACTLY to the network extent (study_area_buffer_3km + 1000 m) in EPSG:28191; boundary
    points become synthetic nodes with negative IDs that belong to one way only. Connections exist ONLY at shared
    original OSM node IDs - never by coordinate coincidence or proximity.
  * Pedestrian travel is two-way: every physical edge is stored as two directed edges (MultiDiGraph).
  * Simplification: transparent chain merging INSIDE one OSM way only (never across ways or attribute changes);
    junctions, dead ends, boundary nodes, tagged OSM nodes and way endpoints are kept. OSMnx simplify_graph is run
    as an independent cross-check.
  * No walking speeds, travel times, slope/stair/barrier costs, snapping or accessibility are computed.

Safety: everything is built and validated in a staging folder first; outputs are committed only if every
mandatory check passes; existing GeoPackage layers and raw data are fingerprinted before/after.

Run: .venv\\Scripts\\python.exe analysis\\06_build_walk_networks.py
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
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
import networkx as nx
import numpy as np
import osmnx as ox
import pandas as pd
import pyogrio
import pyproj
import shapely
from pyproj import Geod
from pyproj.transformer import TransformerGroup

PROJECT = Path(__file__).resolve().parents[1]
DAY = "2026-12-13"
RAW_ROADS = PROJECT / "data/raw/osm" / DAY / "roads"
RAW_CTX = PROJECT / "data/raw/osm" / DAY / "road_context"
GPKG = PROJECT / "data/processed/nablus_health.gpkg"
NET_DIR = PROJECT / "data/processed/networks"
QA_DIR = PROJECT / "data/processed/qa"
RULES_FILE = PROJECT / "analysis/05c_pedestrian_rules_assessment.py"
FROZEN_RULES_SHA256 = "2fd83fc93c9de156b061ea02e2818da4b1839528c7674581ef4f837e4ff70111"
FROZEN_RULE_VERSION = "draft-3.1 (2026-12-13; exact zone clipping)"
OSGEO_PY = Path(r"C:\Users\hp\AppData\Local\Programs\OSGeo4W\bin\python-qgis-ltr.bat")

EXISTING_LAYERS = ["localities", "study_area", "study_area_buffer_3km", "health_facilities", "health_facility_footprints",
                   "context_health_buildings", "context_settlements", "health_excluded", "emergency_ambulance_stations",
                   "health_dedup_log"]
MAIN_NEW_LAYERS = ["network_extent", "walk_strict_edges", "walk_strict_nodes", "walk_inclusive_edges",
                   "walk_inclusive_nodes", "walk_components", "road_barriers", "road_checkpoints"]
AUDIT_GPKG_NAME = "walk_network_audit.gpkg"
AUDIT_LAYERS = ["walk_segments", "walk_segment_nodes", "walk_boundary_nodes", "walk_excluded_ways",
                "geometric_crossings_review"]
GRAPHML = {"strict": "walk_strict_28191.graphml", "inclusive": "walk_inclusive_28191.graphml"}
VERSIONS = ("strict", "inclusive")

TAG_COLS = ["highway", "service", "name", "name:ar", "name:en", "ref", "foot", "access", "motor_vehicle", "psv",
            "sidewalk", "surface", "smoothness", "tracktype", "informal", "oneway", "bridge", "tunnel", "layer",
            "junction", "incline", "step_count", "note", "fixme"]
COL = {k: ("osm_oneway" if k == "oneway" else k.replace(":", "_")) for k in TAG_COLS}
DECISION = ["walk_class", "access_status", "inference_basis", "exclusion_type", "filter_reason", "is_steps",
            "ped_caution", "access_uncertain", "surface_caution", "topology_review", "review_flag", "review_reason",
            "in_strict", "in_inclusive"]
DIFFER = ["osm_way_id", "highway", "service", "surface"] + DECISION        # simplification never crosses these
SUM_ATTRS = ["length", "length_geod_m", "len_study_area_m", "len_buffer3km_m", "settlement_overlap_m"]
EDGE_INT = ["osm_way_id", "osm_way_version", "is_steps", "ped_caution", "access_uncertain", "surface_caution",
            "topology_review", "review_flag", "in_strict", "in_inclusive", "n_segments", "n_clipped_segments",
            "touches_extent_boundary", "is_self_loop", "has_parallel"]
EDGE_FLOAT = ["length_geod_m", "len_study_area_m", "len_buffer3km_m", "settlement_overlap_m", "comp_length_m"]
NODE_INT = ["osm_node_id", "street_count", "is_dead_end", "is_junction", "is_boundary", "has_barrier_tag",
            "has_crossing_tag", "has_military_tag", "in_study_area", "in_buffer3km"]
NODE_FLOAT = ["lon", "lat"]
EPS_M = 1e-6


def _json_text(v):
    """OSMnx load_graphml literal-evals strings that start with '{' - restore the exact stored JSON text."""
    return v if isinstance(v, str) else json.dumps(v, ensure_ascii=False, sort_keys=True)


def graphml_dtypes():
    node = {**{k: int for k in NODE_INT}, **{k: float for k in NODE_FLOAT}, "osm_tags_json": _json_text}
    edge = {**{k: int for k in EDGE_INT}, **{k: float for k in EDGE_FLOAT}, "osm_tags_json": _json_text}
    return node, edge


def load_walk_graph(path):
    """Load a walk network GraphML written by this script with all attribute types restored."""
    nd, ed = graphml_dtypes()
    return ox.load_graphml(path, node_dtypes=nd, edge_dtypes=ed)
DISCLAIMER = ("Neither network proves pedestrian safety, legal access or current real-world accessibility. Missing OSM "
              "access tags mean uncertainty; 'inferred' access is a road-class assumption needing local verification. "
              "Checkpoints, settlements and barriers do not modify connectivity.")


def sha_file(p):
    return hashlib.sha256(Path(p).read_bytes()).hexdigest()


def log(*a):
    print(time.strftime("%H:%M:%S"), *a, flush=True)


# =====================================================================================================
# Frozen rules + transformations
# =====================================================================================================
def load_frozen_rules():
    if sha_file(RULES_FILE) != FROZEN_RULES_SHA256:
        sys.exit("STOP: analysis/05c_pedestrian_rules_assessment.py differs from the frozen draft-3.1 version")
    spec = importlib.util.spec_from_file_location("rules05c", RULES_FILE)
    R = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(R)
    if R.RULE_VERSION != FROZEN_RULE_VERSION:
        sys.exit(f"STOP: RULE_VERSION {R.RULE_VERSION!r} != frozen {FROZEN_RULE_VERSION!r}")
    failed = [r for r in R.self_test() + R.boundary_self_test() if not r[1]]
    if failed:
        sys.exit(f"STOP: frozen rule tests failed: {failed}")
    return R


def transformers():
    """Explicit 'Palestine 1923 to WGS 84 (1)' in both directions; no ballpark fallback."""
    def pick(src, dst):
        for tr in TransformerGroup(src, dst, always_xy=True).transformers:
            if "Palestine 1923 to WGS 84 (1)" in tr.description and "allpark" not in tr.description:
                return tr
        sys.exit(f"STOP: explicit transformation not available {src}->{dst}")
    return pick("EPSG:4326", "EPSG:28191"), pick("EPSG:28191", "EPSG:4326")


# =====================================================================================================
# Exact clipping in EPSG:28191
# =====================================================================================================
def clip_segments(seg_xy, poly):
    """seg_xy: list of ((xa, ya), (xb, yb)). Returns per segment: None (outside), "within", or a list of
    (start_xy, end_xy, coords, start_is_a, end_is_b) parts ordered along the segment a->b."""
    segs = shapely.linestrings(seg_xy)
    hits = shapely.intersects(segs, poly)
    within = shapely.within(segs, poly)
    out = [None] * len(seg_xy)
    for i in np.nonzero(hits)[0]:
        if within[i]:
            out[i] = "within"
            continue
        line = segs[i]
        (xa, ya), (xb, yb) = seg_xy[i]
        parts = []
        for g in shapely.get_parts(shapely.intersection(line, poly)):
            if g.geom_type != "LineString" or g.length <= 0:
                continue
            c = list(g.coords)
            if line.project(shapely.Point(c[0])) > line.project(shapely.Point(c[-1])):
                c = c[::-1]                                   # orient along a->b
            parts.append((line.project(shapely.Point(c[0])), c))
        parts.sort(key=lambda t: t[0])
        res = []
        for _, c in parts:
            s_is_a = abs(c[0][0] - xa) < EPS_M and abs(c[0][1] - ya) < EPS_M
            e_is_b = abs(c[-1][0] - xb) < EPS_M and abs(c[-1][1] - yb) < EPS_M
            res.append((c, s_is_a, e_is_b))
        out[i] = res if res else None
    return out


def clip_self_test():
    """Synthetic 28191 tests mirroring the frozen WGS84 boundary tests B1-B4, B6."""
    sq = shapely.Polygon([(0, 0), (1000, 0), (1000, 1000), (0, 1000)])
    u = shapely.Polygon([(0, 0), (3000, 0), (3000, 2000), (2000, 2000), (2000, 1000), (1000, 1000), (1000, 2000), (0, 2000)])
    res = []
    r = clip_segments([((500, 500), (1500, 500))], sq)[0]
    res.append(("C1 crossing -> one part starting at node a, ending at boundary",
                len(r) == 1 and r[0][1] and not r[0][2] and abs(r[0][0][-1][0] - 1000) < EPS_M))
    r = clip_segments([((500, 1500), (2500, 1500))], u)[0]
    res.append(("C3 concave zone -> two separate parts", len(r) == 2 and r[0][1] and r[1][2]))
    r = clip_segments([((-500, 500), (1500, 500))], sq)[0]
    res.append(("C4 pass-through -> one part, both ends on boundary", len(r) == 1 and not r[0][1] and not r[0][2]))
    r = clip_segments([((500, 500), (1000, 500))], sq)[0]
    res.append(("C6 segment ending exactly on edge is 'within'", r == "within"))
    r = clip_segments([((1500, 500), (2500, 500))], sq)[0]
    res.append(("C7 outside segment dropped", r is None))
    return res


# =====================================================================================================
# Core build (pure, deterministic; run twice for the reproducibility check)
# =====================================================================================================
def build_core(R, raw_bytes, zones28, settle_union, tf, tinv, snapshot):
    geod = Geod(ellps="WGS84")
    root = ET.fromstring(raw_bytes)
    nodes = {}
    for n in root.iter("node"):
        nodes[int(n.get("id"))] = {"lon": float(n.get("lon")), "lat": float(n.get("lat")),
                                   "tags": {t.get("k"): t.get("v") for t in n.iter("tag")}}
    ids = np.array(sorted(nodes), dtype=np.int64)
    X, Y = tf.transform(np.array([nodes[i]["lon"] for i in ids]), np.array([nodes[i]["lat"] for i in ids]))
    for i, x, y in zip(ids, X, Y):
        nodes[int(i)]["x"], nodes[int(i)]["y"] = float(x), float(y)

    ways = []
    for w in root.iter("way"):
        tags = {t.get("k"): t.get("v") for t in w.iter("tag")}
        refs = [int(nd.get("ref")) for nd in w.iter("nd")]
        d = R.classify(tags, len(refs) > 2 and refs[0] == refs[-1])
        ways.append({"id": int(w.get("id")), "refs": refs, "tags": tags, "version": int(w.get("version")),
                     "timestamp": w.get("timestamp"), **d})
    ways.sort(key=lambda w: w["id"])
    way_by_id = {w["id"]: w for w in ways}
    for w in ways:
        if any(k in w["tags"] for k in ("oneway:foot", "foot:forward", "foot:backward")):
            sys.exit(f"STOP: way/{w['id']} has foot-specific direction tags - not covered by the approved plan")

    def way_attrs(w):
        a = {"osm_way_id": w["id"], "osmid": w["id"], "osm_way_version": w["version"], "osm_way_timestamp": w["timestamp"],
             **{COL[k]: w["tags"].get(k, "") for k in TAG_COLS},
             "osm_tags_json": json.dumps(w["tags"], ensure_ascii=False, sort_keys=True),
             **{k: w[k] for k in DECISION}, "rule_version": R.RULE_VERSION, "osm_snapshot": snapshot}
        return a

    # ---- segments of Inclusive ways, exact clipping to the extent ------------------------------------
    ext = zones28["extent"]
    raw_segs, zero_len_same_node, zero_len_distinct = [], 0, []
    for w in ways:
        if not w["in_inclusive"]:
            continue
        for k, (a, b) in enumerate(zip(w["refs"][:-1], w["refs"][1:])):
            if a == b:
                zero_len_same_node += 1
                continue
            pa, pb = (nodes[a]["x"], nodes[a]["y"]), (nodes[b]["x"], nodes[b]["y"])
            if pa == pb:
                zero_len_distinct.append(f"way/{w['id']} seg {k}")
            raw_segs.append((w["id"], k, a, b, pa, pb))
    if zero_len_distinct:
        sys.exit(f"STOP: zero-length segments between distinct nodes need a decision: {zero_len_distinct[:10]}")
    clip = clip_segments([(s[4], s[5]) for s in raw_segs], ext)

    pieces, placeholders = [], []
    for s, c in zip(raw_segs, clip):
        wid, k, a, b, pa, pb = s
        if c is None:
            continue
        if c == "within":
            pieces.append({"seg_uid": f"{wid}:{k}", "osm_way_id": wid, "seg_index": k, "part": -1, "is_clipped": 0,
                           "u": a, "v": b, "coords": [pa, pb]})
            continue
        for j, (coords, s_is_a, e_is_b) in enumerate(c):
            p = {"seg_uid": f"{wid}:{k}:p{j}", "osm_way_id": wid, "seg_index": k, "part": j, "is_clipped": 1,
                 "u": a if s_is_a else ("BND", wid, k, j, 0), "v": b if e_is_b else ("BND", wid, k, j, 1),
                 "coords": [coords[0], coords[-1]]}
            for end in ("u", "v"):
                if isinstance(p[end], tuple):
                    placeholders.append((p[end], coords[0] if end == "u" else coords[-1]))
            pieces.append(p)
    bnd_id, bnd_xy = {}, {}
    for i, (key, xy) in enumerate(sorted(placeholders, key=lambda t: t[0][1:])):
        bnd_id[key] = -(i + 1)
        bnd_xy[-(i + 1)] = xy
    for p in pieces:
        for end in ("u", "v"):
            if isinstance(p[end], tuple):
                p[end] = bnd_id[p[end]]
    if bnd_xy:
        blon, blat = tinv.transform(np.array([xy[0] for xy in bnd_xy.values()]), np.array([xy[1] for xy in bnd_xy.values()]))
        for nid, lo, la in zip(bnd_xy, blon, blat):
            nodes[nid] = {"x": bnd_xy[nid][0], "y": bnd_xy[nid][1], "lon": float(lo), "lat": float(la), "tags": {}}

    # ---- piece lengths and descriptive zone attributes (vectorised) ------------------------------------
    geoms = shapely.linestrings([p["coords"] for p in pieces])
    L = shapely.length(geoms)
    lon1 = np.array([nodes[p["u"]]["lon"] for p in pieces]); lat1 = np.array([nodes[p["u"]]["lat"] for p in pieces])
    lon2 = np.array([nodes[p["v"]]["lon"] for p in pieces]); lat2 = np.array([nodes[p["v"]]["lat"] for p in pieces])
    _, _, G_ = geod.inv(lon1, lat1, lon2, lat2)
    Lsa = shapely.length(shapely.intersection(geoms, zones28["study_area"]))
    Lbuf = shapely.length(shapely.intersection(geoms, zones28["buffer3km"]))
    Lset = shapely.length(shapely.intersection(geoms, settle_union))
    for i, p in enumerate(pieces):
        p.update(geometry=geoms[i], length=float(L[i]), length_geod_m=float(G_[i]), len_study_area_m=float(Lsa[i]),
                 len_buffer3km_m=float(Lbuf[i]), settlement_overlap_m=float(Lset[i]),
                 order=(p["seg_index"], p["part"]), **way_attrs(way_by_id[p["osm_way_id"]]))
    pieces.sort(key=lambda p: (p["osm_way_id"], p["order"]))

    # ---- node attributes common to both versions --------------------------------------------------------
    used = sorted({p["u"] for p in pieces} | {p["v"] for p in pieces})
    ux = np.array([nodes[n]["x"] for n in used]); uy = np.array([nodes[n]["y"] for n in used])
    in_sa = dict(zip(used, shapely.contains_xy(zones28["study_area"], ux, uy)))
    in_buf = dict(zip(used, shapely.contains_xy(zones28["buffer3km"], ux, uy)))
    way_ends = defaultdict(set)
    for w in ways:
        way_ends[w["refs"][0]].add(w["id"]); way_ends[w["refs"][-1]].add(w["id"])

    out = {"nodes": nodes, "ways": ways, "pieces": pieces, "used_nodes": used, "in_sa": in_sa, "in_buf": in_buf,
           "zero_len_same_node": zero_len_same_node, "n_boundary_nodes": len(bnd_xy), "versions": {}}
    for ver in VERSIONS:
        out["versions"][ver] = build_version(ver, [p for p in pieces if p[f"in_{ver}"]], nodes, in_sa, in_buf, way_ends)
    return out


def build_version(ver, P, nodes, in_sa, in_buf, way_ends):
    """Physical pieces P of one version -> components, kept nodes, chains (simplified edges)."""
    adj = defaultdict(list)
    for i, p in enumerate(P):
        adj[p["u"]].append(i); adj[p["v"]].append(i)

    # components (union-find over shared node IDs only)
    parent = {}

    def find(x):
        while parent.setdefault(x, x) != x:
            parent[x] = parent[parent[x]]; x = parent[x]
        return x
    for p in P:
        a, b = find(p["u"]), find(p["v"])
        if a != b:
            parent[max(a, b)] = min(a, b)
    comp_len, comp_bnd, comp_nodes = defaultdict(float), defaultdict(int), defaultdict(int)
    for n in adj:
        comp_nodes[find(n)] += 1
        if n < 0:
            comp_bnd[find(n)] += 1
    for p in P:
        comp_len[find(p["u"])] += p["length"]
    order = sorted(comp_len, key=lambda r: (-comp_len[r], r))
    cid = {r: f"C{i + 1:04d}" for i, r in enumerate(order)}
    ctype = {r: ("largest" if i == 0 else ("other_touches_extent_boundary" if comp_bnd[r] else "other_interior"))
             for i, r in enumerate(order)}

    # kept nodes (only these become nodes of the simplified graph)
    keep = {}
    for n, inc in adj.items():
        reasons = []
        if len(inc) != 2:
            reasons.append("dead_end" if len(inc) == 1 else "junction")
        if n < 0:
            reasons.append("extent_boundary")
        if n > 0 and nodes[n]["tags"]:
            reasons.append("tagged_osm_node")
        if n in way_ends and any(P[i]["osm_way_id"] in way_ends[n] for i in inc):
            reasons.append("way_endpoint")
        if len(inc) == 2 and any(P[inc[0]][a] != P[inc[1]][a] for a in DIFFER):
            reasons.append("attribute_change")
        if reasons:
            keep[n] = "+".join(reasons)

    # chains: walk from kept nodes through ordinary degree-2 nodes
    visited, chains = set(), []
    for n in sorted(keep):
        for i in sorted(adj[n], key=lambda i: (P[i]["osm_way_id"], P[i]["order"])):
            if i in visited:
                continue
            seq_nodes, seq = [n], [i]
            visited.add(i)
            cur = P[i]["v"] if P[i]["u"] == n else P[i]["u"]
            while cur not in keep:
                nxt = [j for j in adj[cur] if j != seq[-1]]
                assert len(nxt) == 1, f"node {cur} is not a simple degree-2 node"
                seq_nodes.append(cur); seq.append(nxt[0]); visited.add(nxt[0])
                cur = P[nxt[0]]["v"] if P[nxt[0]]["u"] == cur else P[nxt[0]]["u"]
            seq_nodes.append(cur)
            if P[seq[0]]["order"] > P[seq[-1]]["order"]:       # orient along the OSM way direction
                seq, seq_nodes = seq[::-1], seq_nodes[::-1]
            chains.append((seq, seq_nodes))
    assert len(visited) == len(P), f"{ver}: {len(P) - len(visited)} pieces not reached by any chain"

    edges = []
    pair_count = Counter()
    for seq, sn in chains:
        f, l = P[seq[0]], P[seq[-1]]
        assert len({P[i]["osm_way_id"] for i in seq}) == 1, "chain crosses OSM ways"
        assert [P[i]["order"] for i in seq] == sorted(P[i]["order"] for i in seq), "chain not monotonic along way"
        coords = [(nodes[x]["x"], nodes[x]["y"]) for x in sn]
        e = {a: f[a] for a in f if a not in ("coords", "geometry", "u", "v", "seg_uid", "seg_index", "part",
                                                 "is_clipped", "order") + tuple(SUM_ATTRS)}
        e.update({s: sum(P[i][s] for i in seq) for s in SUM_ATTRS})
        e.update(physical_edge_uid=f"{ver}:{f['osm_way_id']}:{f['seg_uid']}..{l['seg_uid']}", u=sn[0], v=sn[-1],
                 seg_uids="|".join(P[i]["seg_uid"] for i in seq), node_path="|".join(map(str, sn)),
                 n_segments=len(seq), n_clipped_segments=sum(P[i]["is_clipped"] for i in seq),
                 touches_extent_boundary=int(sn[0] < 0 or sn[-1] < 0), is_self_loop=int(sn[0] == sn[-1]),
                 geometry=shapely.LineString(coords), component_id=cid[find(sn[0])], comp_type=ctype[find(sn[0])])
        pair_count[frozenset((sn[0], sn[-1]))] += 1
        edges.append(e)
    for e in edges:
        e["has_parallel"] = int(pair_count[frozenset((e["u"], e["v"]))] > 1)
    clen = {cid[r]: comp_len[r] for r in cid}
    for e in edges:
        e["comp_length_m"] = clen[e["component_id"]]

    node_rec = {}
    for n in keep:
        nd = nodes[n]
        tags = nd["tags"]
        node_rec[n] = {"node_id": n, "osm_node_id": n if n > 0 else 0, "node_type": "osm" if n > 0 else "boundary_clip",
                       "x": nd["x"], "y": nd["y"], "lon": nd["lon"], "lat": nd["lat"], "keep_reason": keep[n],
                       "street_count": len(adj[n]), "is_dead_end": int(len(adj[n]) == 1),
                       "is_junction": int(len(adj[n]) >= 3), "is_boundary": int(n < 0),
                       "has_barrier_tag": int("barrier" in tags), "has_crossing_tag": int(tags.get("highway") == "crossing" or "crossing" in tags),
                       "has_military_tag": int("military" in tags), "osm_tags_json": json.dumps(tags, ensure_ascii=False, sort_keys=True),
                       "component_id": cid[find(n)], "comp_type": ctype[find(n)], "in_study_area": int(in_sa[n]),
                       "in_buffer3km": int(in_buf[n])}
    comps = []
    for r in order:
        mem = [e for e in edges if e["component_id"] == cid[r]]
        comps.append({"network_version": ver, "component_id": cid[r], "comp_type": ctype[r],
                      "touches_extent_boundary": int(comp_bnd[r] > 0), "n_boundary_nodes": comp_bnd[r],
                      "n_nodes_segment_graph": comp_nodes[r], "n_physical_edges": len(mem),
                      "n_segments": sum(e["n_segments"] for e in mem), "length_m": comp_len[r],
                      "len_study_area_m": sum(e["len_study_area_m"] for e in mem),
                      "len_buffer3km_m": sum(e["len_buffer3km_m"] for e in mem)})
    return {"P": P, "adj": adj, "keep": keep, "edges": edges, "node_rec": node_rec, "comps": comps,
            "node_comp": {n: cid[find(n)] for n in adj}}


# =====================================================================================================
# Graph objects
# =====================================================================================================
def directed_simplified_graph(ver, V):
    G = nx.MultiDiGraph(crs="EPSG:28191", network_version=ver, rule_version=FROZEN_RULE_VERSION)
    for n in sorted(V["node_rec"]):
        r = V["node_rec"][n]
        G.add_node(n, **{k: v for k, v in r.items() if k != "node_id"})
    for e in sorted(V["edges"], key=lambda e: e["physical_edge_uid"]):
        base = {k: v for k, v in e.items() if k not in ("u", "v", "physical_edge_uid")}
        G.add_edge(e["u"], e["v"], **base, physical_edge_uid=e["physical_edge_uid"], edge_uid=e["physical_edge_uid"] + ":f",
                   direction="forward", reversed=False, oneway=False)
        rb = dict(base)
        rb.update(geometry=shapely.LineString(list(e["geometry"].coords)[::-1]),
                  seg_uids="|".join(e["seg_uids"].split("|")[::-1]), node_path="|".join(e["node_path"].split("|")[::-1]))
        G.add_edge(e["v"], e["u"], **rb, physical_edge_uid=e["physical_edge_uid"], edge_uid=e["physical_edge_uid"] + ":r",
                   direction="reverse", reversed=True, oneway=False)
    return G


def directed_segment_graph(ver, P, nodes):
    G = nx.MultiDiGraph(crs="EPSG:28191", network_version=ver + "_segments")
    for n in sorted({p["u"] for p in P} | {p["v"] for p in P}):
        G.add_node(n, x=nodes[n]["x"], y=nodes[n]["y"])
    for p in P:
        G.add_edge(p["u"], p["v"], edge_uid=f"{ver}:{p['seg_uid']}:f", seg_uid=p["seg_uid"], length=p["length"], osmid=p["osm_way_id"])
        G.add_edge(p["v"], p["u"], edge_uid=f"{ver}:{p['seg_uid']}:r", seg_uid=p["seg_uid"], length=p["length"], osmid=p["osm_way_id"])
    return G


# =====================================================================================================
# Tables
# =====================================================================================================
def to_gdf(records, drop=()):
    df = pd.DataFrame([{k: v for k, v in r.items() if k not in drop} for r in records])
    return gpd.GeoDataFrame(df, geometry="geometry", crs="EPSG:28191")


def tables(core, ctx_elements, zones28, tf, snapshot, download_date):
    T = {}
    T["network_extent"] = gpd.GeoDataFrame(
        [{"name": "walk network extent", "definition": "study_area_buffer_3km buffered by 1000 m (EPSG:28191)",
          "area_km2": zones28["extent"].area / 1e6, "rule_version": FROZEN_RULE_VERSION, "geometry": zones28["extent"]}],
        geometry="geometry", crs="EPSG:28191")
    for ver in VERSIONS:
        V = core["versions"][ver]
        T[f"walk_{ver}_edges"] = to_gdf(sorted(
            [{**{k: v for k, v in e.items()}, "network_version": ver, "edge_uid_forward": e["physical_edge_uid"] + ":f",
              "edge_uid_reverse": e["physical_edge_uid"] + ":r", "length_m": e["length"]} for e in V["edges"]],
            key=lambda r: r["physical_edge_uid"]), drop=("osmid", "length"))
        T[f"walk_{ver}_nodes"] = to_gdf(sorted(
            [{**r, "network_version": ver, "geometry": shapely.Point(r["x"], r["y"])} for r in V["node_rec"].values()],
            key=lambda r: r["node_id"]))
    T["walk_components"] = pd.DataFrame([c for ver in VERSIONS for c in core["versions"][ver]["comps"]])

    nodes = core["nodes"]
    seg_rows = []
    for p in core["pieces"]:
        r = {k: v for k, v in p.items() if k not in ("coords", "order", "osmid")}
        r["length_m"] = r.pop("length")
        seg_rows.append(r)
    T["walk_segments"] = to_gdf(seg_rows)
    used = core["used_nodes"]
    T["walk_segment_nodes"] = to_gdf([
        {"node_id": n, "osm_node_id": n if n > 0 else 0, "node_type": "osm" if n > 0 else "boundary_clip",
         "x": nodes[n]["x"], "y": nodes[n]["y"], "lon": nodes[n]["lon"], "lat": nodes[n]["lat"],
         "osm_tags_json": json.dumps(nodes[n]["tags"], ensure_ascii=False, sort_keys=True),
         "in_study_area": int(core["in_sa"][n]), "in_buffer3km": int(core["in_buf"][n]),
         "geometry": shapely.Point(nodes[n]["x"], nodes[n]["y"])} for n in used])
    T["walk_boundary_nodes"] = T["walk_segment_nodes"][T["walk_segment_nodes"]["node_type"] == "boundary_clip"].copy()

    ext = zones28["extent"]
    ex = []
    for w in core["ways"]:
        if w["in_inclusive"]:
            continue
        g = shapely.LineString([(nodes[r]["x"], nodes[r]["y"]) for r in w["refs"]])
        ex.append({"osm_way_id": w["id"], **{COL[k]: w["tags"].get(k, "") for k in TAG_COLS},
                   **{k: w[k] for k in DECISION}, "in_extent_positive_length": int(shapely.length(shapely.intersection(g, ext)) > 0),
                   "osm_tags_json": json.dumps(w["tags"], ensure_ascii=False, sort_keys=True),
                   "rule_version": FROZEN_RULE_VERSION, "note": "raw way geometry (not clipped), excluded from both networks",
                   "geometry": g})
    T["walk_excluded_ways"] = to_gdf(ex)

    # geometric crossings without a shared node (never connected)
    P = core["pieces"]
    geoms = np.array([p["geometry"] for p in P])
    tree = shapely.STRtree(geoms)
    a_idx, b_idx = tree.query(geoms, predicate="intersects")
    rows = []
    for i, j in zip(a_idx, b_idx):
        if i >= j:
            continue
        pi, pj = P[i], P[j]
        if {pi["u"], pi["v"]} & {pj["u"], pj["v"]}:
            continue
        inter = shapely.intersection(geoms[i], geoms[j])
        kind = "overlap" if inter.geom_type in ("LineString", "MultiLineString") else "point"
        pt = inter if inter.geom_type == "Point" else shapely.point_on_surface(inter)
        grade = any(P[x][c] not in ("", "0", "no") for x in (i, j) for c in ("bridge", "tunnel", "layer"))
        ends = {tuple(np.round(c, 6)) for x in (i, j) for c in (P[x]["coords"][0], P[x]["coords"][-1])}
        touch = tuple(np.round((pt.x, pt.y), 6)) in ends
        rows.append({"seg_uid_a": pi["seg_uid"], "seg_uid_b": pj["seg_uid"], "osm_way_a": pi["osm_way_id"],
                     "osm_way_b": pj["osm_way_id"], "highway_a": pi["highway"], "highway_b": pj["highway"],
                     "same_way": int(pi["osm_way_id"] == pj["osm_way_id"]), "intersection_kind": kind,
                     "endpoint_touch": int(touch),
                     "category": "grade_separated_tagged" if grade else ("touch_without_shared_node" if touch else "crossing_without_shared_node"),
                     "both_in_strict": int(pi["in_strict"] and pj["in_strict"]), "connected": 0,
                     "note": "no shared OSM node -> NOT connected in either network; review only", "geometry": pt})
    T["geometric_crossings_review"] = to_gdf(rows) if rows else gpd.GeoDataFrame(
        columns=["seg_uid_a", "geometry"], geometry="geometry", crs="EPSG:28191")

    # context layers (no connectivity effect)
    on_net = set(used)
    bar, chk = [], []
    for e in ctx_elements:
        if e["type"] != "node":
            continue
        t = e.get("tags", {})
        x, y = tf.transform(e["lon"], e["lat"])
        rec = {"osm_type": "node", "osm_id": e["id"], "barrier": t.get("barrier", ""), "military": t.get("military", ""),
               "name": t.get("name", ""), "name_ar": t.get("name:ar", ""), "name_en": t.get("name:en", ""),
               "osm_date": (e.get("timestamp") or "")[:10], "osm_version": e.get("version", 0),
               "on_walk_segment_graph": int(e["id"] in on_net), "in_extent": int(shapely.contains_xy(ext, x, y)),
               "tags_json": json.dumps(t, ensure_ascii=False, sort_keys=True), "source": "OpenStreetMap (ODbL)",
               "download_date": download_date, "osm_snapshot": snapshot,
               "note": "context only; does not modify network connectivity; OSM data may be incomplete or outdated",
               "geometry": shapely.Point(x, y)}
        if "barrier" in t:
            bar.append(rec)
        if t.get("military") == "checkpoint" or t.get("barrier") == "checkpoint" or "checkpoint" in t:
            chk.append(rec)
    T["road_barriers"] = to_gdf(bar)
    T["road_checkpoints"] = to_gdf(chk)
    return T


def fingerprint_df(df, key=None):
    d = pd.DataFrame(df).copy()
    if "geometry" in d.columns:
        d["geometry"] = [shapely.to_wkb(g, hex=True) if isinstance(g, shapely.Geometry) else ("" if g is None else str(g))
                         for g in d["geometry"]]
    cols = sorted(d.columns)
    d = d[cols]
    d = d.sort_values(key if key else cols).reset_index(drop=True)
    return hashlib.sha256(d.to_csv(index=False).encode("utf-8")).hexdigest()


def fingerprint_existing():
    fp = {}
    for lyr in EXISTING_LAYERS:
        df = pyogrio.read_dataframe(GPKG, layer=lyr)
        fp[lyr] = fingerprint_df(df)
    return fp


# =====================================================================================================
# Validation
# =====================================================================================================
def validate(R, core, core2, T, G, Gseg, staged, zones28, tinv, assess):
    checks = []

    def chk(cid, desc, expected, actual, ok, mandatory=True):
        checks.append({"id": cid, "check": desc, "expected": str(expected), "actual": str(actual),
                       "passed": bool(ok), "mandatory": mandatory})
        log(("PASS " if ok else "FAIL ") + cid, desc, "|", actual)

    pieces = core["pieces"]
    ways = core["ways"]
    wby = {w["id"]: w for w in ways}
    S = {v: {p["seg_uid"] for p in core["versions"][v]["P"]} for v in VERSIONS}
    ext = zones28["extent"]
    pos_in_ext = {}
    for w in ways:
        g = shapely.LineString([(core["nodes"][r]["x"], core["nodes"][r]["y"]) for r in w["refs"]])
        pos_in_ext[w["id"]] = shapely.length(shapely.intersection(g, ext)) > 0
    in_graph = {v: {p["osm_way_id"] for p in core["versions"][v]["P"]} for v in VERSIONS}

    # V0 clipping self tests
    ct = clip_self_test()
    chk("V0", "EPSG:28191 clipping synthetic tests", "all pass", f"{sum(o for _, o in ct)}/{len(ct)}", all(o for _, o in ct))
    # V1 subset
    chk("V1", "Strict segments subset of Inclusive (seg_uid)", "0 Strict-only", len(S["strict"] - S["inclusive"]),
        S["strict"] <= S["inclusive"])
    # V2 prohibited / excluded never present
    bad = [w["id"] for w in ways if not w["in_inclusive"] and (w["id"] in in_graph["inclusive"])]
    proh = [w["id"] for w in ways if w["tags"].get("foot") in ("no", "use_sidepath") and w["id"] in in_graph["inclusive"]]
    chk("V2", "No excluded / foot-prohibited way in any network", 0, len(bad) + len(proh), not bad and not proh)
    # V3 special cases (only ways with positive length inside the extent)
    exp_both_out = ["37164812", "882148956", "895999790", "895999793", "895999794", "895999795", "895999796",
                    "682409754", "691490602", "863741479", "1223726562", "1223726563", "1223726564", "1249242932",
                    "1249242942", "1558544815"]
    exp_both_in = ["605294874", "882148949", "882148960", "1176856186"]
    errs = []
    for wid in map(int, exp_both_out):
        if wid in in_graph["inclusive"] or wid in in_graph["strict"]:
            errs.append(f"{wid} present")
    applicable_in = [w for w in map(int, exp_both_in) if pos_in_ext[w]]
    for wid in applicable_in:
        if wid not in in_graph["strict"] or wid not in in_graph["inclusive"]:
            errs.append(f"{wid} missing")
    chk("V3", "Special cases (E1/E2/E3/P2 absent; R1 + track S6a present where inside extent)",
        f"{len(exp_both_out)} absent, {len(applicable_in)} present", errs or "ok", not errs)
    # V4 R11
    r11 = [w for w in ways if w["tags"].get("service") in ("driveway", "parking_aisle", "drive-through")
           and w["tags"].get("highway") != "service"]
    r11_app = [w for w in r11 if pos_in_ext[w["id"]]]
    r11_bad = [w["id"] for w in r11_app if not (w["id"] in in_graph["strict"] and w["id"] in in_graph["inclusive"]
                                                and "R11" in w["review_reason"])]
    chk("V4", "R11 ways in both versions, flagged", f"{len(r11)} total / {len(r11_app)} in extent", r11_bad or "ok",
        len(r11) == 14 and not r11_bad)
    # V5 R7
    r7 = [w for w in ways if w["topology_review"]]
    r7_app = [w for w in r7 if pos_in_ext[w["id"]]]
    r7_bad = [w["id"] for w in r7_app if w["in_inclusive"] and w["id"] not in in_graph["inclusive"]]
    r7_flag = all(e["topology_review"] == 1 for v in VERSIONS for e in core["versions"][v]["edges"]
                  if wby[e["osm_way_id"]]["topology_review"])
    chk("V5", "R7 closed ways retained with topology_review=1 (no ring removed)",
        f"{len(r7)} total / {len(r7_app)} in extent", r7_bad or "ok", len(r7) == 26 and not r7_bad and r7_flag)
    # V6 geometry validity and positive length
    nbad = 0
    for v in VERSIONS:
        for e in core["versions"][v]["edges"]:
            if not e["geometry"].is_valid or e["length"] <= 0 or e["geometry"].is_empty:
                nbad += 1
    nbad += sum(1 for p in pieces if p["length"] <= 0 or not p["geometry"].is_valid)
    chk("V6", "Valid geometries, positive lengths (segments + simplified edges)", 0, nbad, nbad == 0)
    chk("V6b", "Raw repeated-node segments skipped (a==b, no topological meaning)", "reported",
        core["zero_len_same_node"], True, mandatory=False)
    # V7 no invented nodes / no false junctions
    osm_nodes = {p["u"] for p in pieces if p["u"] > 0} | {p["v"] for p in pieces if p["v"] > 0}
    raw_refs = {r for w in ways for r in w["refs"]}
    invented = [n for n in osm_nodes if n not in raw_refs]
    cr = T["geometric_crossings_review"]
    pseg = {p["seg_uid"]: p for p in pieces}
    shared = 0
    if len(cr) and "seg_uid_b" in cr:
        for a_, b_ in zip(cr.seg_uid_a, cr.seg_uid_b):
            if {pseg[a_]["u"], pseg[a_]["v"]} & {pseg[b_]["u"], pseg[b_]["v"]}:
                shared += 1
    n_nodes_expected = len(osm_nodes) + core["n_boundary_nodes"]
    chk("V7", "Graph nodes = original OSM nodes + boundary nodes only; listed geometric crossings share no node",
        f"0 invented, nodes = {n_nodes_expected}", f"invented={len(invented)}, nodes={len(core['used_nodes'])}, "
        f"crossings listed={len(cr)}, crossings sharing a node={shared}",
        not invented and shared == 0 and len(core["used_nodes"]) == n_nodes_expected)
    # V8 boundary nodes
    deg = Counter()
    for p in pieces:
        deg[p["u"]] += 1; deg[p["v"]] += 1
    bdeg = [n for n in deg if n < 0 and deg[n] != 1]
    chk("V8", "Each boundary node has exactly one incident segment (no joins at the boundary)", 0, len(bdeg), not bdeg)
    # V9-V10 components & length conservation
    for v in VERSIONS:
        V = core["versions"][v]
        seg_len = sum(p["length"] for p in V["P"])
        edge_len = sum(e["length"] for e in V["edges"])
        geom_len = sum(e["geometry"].length for e in V["edges"])
        chk(f"V10-{v}", f"{v}: physical length conserved by simplification (segments = edges = geometry)",
            f"{seg_len / 1000:.6f} km", f"edges {edge_len / 1000:.6f}, geometry {geom_len / 1000:.6f}",
            abs(seg_len - edge_len) < 1e-3 and abs(seg_len - geom_len) < 1e-3)
        dir_len = sum(d["length"] for _, _, d in G[v].edges(data=True))
        chk(f"V10b-{v}", f"{v}: directed edge length = 2 x physical length", f"{2 * seg_len / 1000:.3f} km",
            f"{dir_len / 1000:.3f} km", abs(dir_len - 2 * seg_len) < 1e-3)
        per_comp_ok = all(abs(c["length_m"] - sum(e["length"] for e in V["edges"] if e["component_id"] == c["component_id"])) < 1e-3
                          for c in V["comps"])
        chk(f"V10c-{v}", f"{v}: length conserved per component", "all", per_comp_ok, per_comp_ok)
        ncs = nx.number_connected_components(nx.Graph(Gseg[v].to_undirected()))
        ncg = nx.number_connected_components(nx.Graph(G[v].to_undirected()))
        chk(f"V9-{v}", f"{v}: components identical before/after simplification; all retained",
            len(V["comps"]), f"segment graph {ncs}, simplified {ncg}", ncs == ncg == len(V["comps"]))
        # V16 directed uniqueness, f/r pairs
        uids = [d["edge_uid"] for _, _, d in G[v].edges(data=True)]
        pairs = Counter(d["physical_edge_uid"] for _, _, d in G[v].edges(data=True))
        chk(f"V16-{v}", f"{v}: directed edge_uid unique; exactly 2 directed edges per physical edge",
            f"{len(V['edges'])} physical x 2", f"{len(uids)} directed, {len(set(uids))} unique, pairs!=2: "
            f"{sum(1 for c in pairs.values() if c != 2)}",
            len(uids) == len(set(uids)) == 2 * len(V["edges"]) and all(c == 2 for c in pairs.values()))
        # V17 segment identity & multiplicity
        cnt = Counter(s for e in V["edges"] for s in e["seg_uids"].split("|"))
        chk(f"V17-{v}", f"{v}: every segment appears exactly once in the simplified edges",
            len(V["P"]), f"{len(cnt)} distinct, max multiplicity {max(cnt.values())}",
            set(cnt) == {p["seg_uid"] for p in V["P"]} and max(cnt.values()) == 1)
        # direction lineage
        dir_ok = True
        for u_, v_, d in G[v].edges(data=True):
            npth = d["node_path"].split("|")
            if int(npth[0]) != u_ or int(npth[-1]) != v_:
                dir_ok = False; break
            c0 = d["geometry"].coords[0]
            if abs(c0[0] - G[v].nodes[u_]["x"]) > EPS_M or abs(c0[1] - G[v].nodes[u_]["y"]) > EPS_M:
                dir_ok = False; break
        chk(f"V16b-{v}", f"{v}: node_path, seg_uids and geometry follow each directed edge's direction", True, dir_ok, dir_ok)
        # V18 routing equivalence
        rng = random.Random(42)
        kept = sorted(V["keep"])
        srcs = rng.sample(kept, min(40, len(kept)))
        maxdiff, mism = 0.0, 0
        for s_ in srcs:
            d1 = nx.single_source_dijkstra_path_length(G[v], s_, weight="length")
            d2 = nx.single_source_dijkstra_path_length(Gseg[v], s_, weight="length")
            for t_ in kept:
                a_, b_ = d1.get(t_), d2.get(t_)
                if (a_ is None) != (b_ is None):
                    mism += 1
                elif a_ is not None:
                    maxdiff = max(maxdiff, abs(a_ - b_))
        chk(f"V18-{v}", f"{v}: routing equivalence simplified vs unsimplified (40 sources x all kept nodes)",
            "reachability identical, max diff < 1e-6 m", f"mismatches {mism}, max diff {maxdiff:.2e} m",
            mism == 0 and maxdiff < 1e-6)
        # V21 OSMnx cross-check of the endpoint set
        H = Gseg[v].copy()
        nx.set_node_attributes(H, {n: 1 for n in V["keep"]}, "keep_node")    # attribute ONLY on kept nodes
        for u_, v_, k_, d in H.edges(keys=True, data=True):
            d.update({a: core_piece_attr(core, d["seg_uid"], a) for a in DIFFER})
        Hs = ox.simplify_graph(H, node_attrs_include=["keep_node"], edge_attrs_differ=DIFFER, remove_rings=False)
        same_nodes = set(Hs.nodes) == set(V["keep"])
        hl = sum(d["length"] for _, _, d in Hs.edges(data=True)) / 2
        chk(f"V21-{v}", f"{v}: OSMnx simplify_graph cross-check (same kept nodes, same length, same edge count)",
            f"{len(V['keep'])} nodes, {len(V['edges'])} physical edges",
            f"{Hs.number_of_nodes()} nodes, {Hs.number_of_edges() / 2:.0f} physical edges, length diff "
            f"{abs(hl - sum(p['length'] for p in V['P'])):.3e} m",
            same_nodes and Hs.number_of_edges() == 2 * len(V["edges"]) and abs(hl - sum(p["length"] for p in V["P"])) < 1e-3)

    # V11 consistency with the approved draft-3.1 assessment (WGS84 clipping)
    ext_wgs = shapely.transform(ext, lambda x, y: tinv.transform(x, y), interleaved=False)
    shapely.prepare(ext_wgs)
    coords_ll = {n: (core["nodes"][n]["lon"], core["nodes"][n]["lat"]) for n in raw_refs}
    geod = Geod(ellps="WGS84")
    for v in VERSIONS:
        sel = [{"id": w["id"], "refs": w["refs"]} for w in ways if w[f"in_{v}"]]
        wp = R.clip_way_pieces(sel, ext_wgs, coords_ll, geod)
        wpieces = [p for lst in wp.values() for p in lst]
        st, roots, _ = R.components(wpieces)
        mine = core["versions"][v]
        km_wgs = sum(p[2] for p in wpieces)
        km_geod_mine = sum(p["length_geod_m"] for p in mine["P"]) / 1000
        km_planar = sum(p["length"] for p in mine["P"]) / 1000
        nb_wgs = sum(1 for p in wpieces for n in p[1] if R.is_boundary_id(n))
        nb_mine = sum(1 for p in mine["P"] for n in (p["u"], p["v"]) if n < 0)
        # partition comparison on OSM nodes
        a2b, b2a = defaultdict(set), defaultdict(set)
        for n, c in mine["node_comp"].items():
            if n > 0 and n in roots:
                a2b[c].add(roots[n]); b2a[roots[n]].add(c)
        split = sum(1 for s_ in a2b.values() if len(s_) > 1); merged = sum(1 for s_ in b2a.values() if len(s_) > 1)
        a_ = assess["connectivity_topology_only"]["extent"][v]
        chk(f"V11-{v}", f"{v}: EPSG:28191 build vs approved WGS84 exact-clipping assessment (extent)",
            f"{a_['components']} components, {a_['total_km']} km",
            f"components {len(mine['comps'])} vs WGS84-recomputed {st['components']}; geodesic km {km_geod_mine:.3f} vs "
            f"{km_wgs:.3f}; planar km {km_planar:.3f}; boundary endpoints {nb_mine} vs {nb_wgs}; partition split {split}, merged {merged}",
            len(mine["comps"]) == a_["components"] == st["components"] and abs(km_wgs - a_["total_km"]) < 0.01
            and abs(km_geod_mine - km_wgs) / km_wgs < 0.002 and split == 0 and merged == 0)
        chk(f"V12-{v}", f"{v}: planar EPSG:28191 vs geodesic length", "reported", f"planar {km_planar:.3f} km, geodesic "
            f"{km_geod_mine:.3f} km, diff {100 * (km_planar - km_geod_mine) / km_geod_mine:+.4f}%", True, mandatory=False)

    # V15 every Inclusive way with positive length in the extent is present
    miss = [w["id"] for w in ways if w["in_inclusive"] and pos_in_ext[w["id"]] and w["id"] not in in_graph["inclusive"]]
    chk("V15", "Every eligible way with positive length inside the extent is present", 0, len(miss), not miss)
    # V22 settlement overlap
    so = sum(p["settlement_overlap_m"] for p in pieces)
    chk("V22", "settlement_overlap_m from the UNION of settlement polygons (no double count); descriptive only",
        "<= piece length everywhere", f"total {so / 1000:.3f} km", all(p["settlement_overlap_m"] <= p["length"] + 1e-6 for p in pieces))
    # V13 reproducibility
    fp1 = {k: fingerprint_df(v) for k, v in tables_fp_inputs(core).items()}
    fp2 = {k: fingerprint_df(v) for k, v in tables_fp_inputs(core2).items()}
    chk("V13", "Reproducibility: two independent builds from the same snapshot are identical", "identical",
        "identical" if fp1 == fp2 else [k for k in fp1 if fp1[k] != fp2[k]], fp1 == fp2)
    # V19 GraphML round trip + V20 lossless segment reconstruction
    for v in VERSIONS:
        H = load_walk_graph(staged / GRAPHML[v])
        ok, why = graphs_equal(G[v], H)
        chk(f"V19-{v}", f"{v}: GraphML save/reload identical (IDs, types, geometry, direction, connectivity)", True, why, ok)
        ok2, why2 = reconstruct_segments_equal(staged / AUDIT_GPKG_NAME, v, Gseg[v])
        chk(f"V20-{v}", f"{v}: unsimplified segment graph reconstructed losslessly from the audit GeoPackage", True, why2, ok2)
    return checks


_PIECE_IDX = {}


def core_piece_attr(core, seg_uid, attr):
    if id(core) not in _PIECE_IDX:
        _PIECE_IDX[id(core)] = {p["seg_uid"]: p for p in core["pieces"]}
    return _PIECE_IDX[id(core)][seg_uid][attr]


def tables_fp_inputs(core):
    out = {"pieces": pd.DataFrame([{k: (v.wkt if k == "geometry" else v) for k, v in p.items() if k not in ("coords", "order")}
                                   for p in core["pieces"]])}
    for v in VERSIONS:
        V = core["versions"][v]
        out[f"{v}_edges"] = pd.DataFrame([{k: (x.wkt if k == "geometry" else x) for k, x in e.items()} for e in V["edges"]])
        out[f"{v}_nodes"] = pd.DataFrame(list(V["node_rec"].values()))
    return out


def graphs_equal(G1, G2):
    if set(G1.nodes) != set(G2.nodes):
        return False, "node sets differ"
    for n, d in G1.nodes(data=True):
        for k, v in d.items():
            w = G2.nodes[n].get(k)
            if type(v) is not type(w) or (v != w and not (isinstance(v, float) and abs(v - w) < 1e-9)):
                return False, f"node {n} attr {k}: {v!r} vs {w!r}"
    e1 = {d["edge_uid"]: (u, v, d) for u, v, d in G1.edges(data=True)}
    e2 = {d["edge_uid"]: (u, v, d) for u, v, d in G2.edges(data=True)}
    if set(e1) != set(e2):
        return False, "edge_uid sets differ"
    for uid, (u, v, d) in e1.items():
        u2, v2, d2 = e2[uid]
        if (u, v) != (u2, v2):
            return False, f"direction differs for {uid}"
        for k, x in d.items():
            y = d2.get(k)
            if k == "geometry":
                if not x.equals_exact(y, 1e-6):
                    return False, f"{uid} geometry"
            elif type(x) is not type(y) and not (isinstance(x, (bool, np.bool_)) and isinstance(y, bool)):
                return False, f"{uid} attr {k} type {type(x).__name__} vs {type(y).__name__}"
            elif x != y and not (isinstance(x, float) and abs(x - y) < 1e-6):
                return False, f"{uid} attr {k}: {x!r} vs {y!r}"
    if nx.number_connected_components(nx.Graph(G1.to_undirected())) != nx.number_connected_components(nx.Graph(G2.to_undirected())):
        return False, "component count differs"
    return True, f"{G1.number_of_nodes()} nodes, {G1.number_of_edges()} directed edges identical"


def reconstruct_segments_equal(audit_path, ver, Gseg):
    seg = pyogrio.read_dataframe(audit_path, layer="walk_segments")
    nd = pyogrio.read_dataframe(audit_path, layer="walk_segment_nodes")
    seg = seg[seg[f"in_{ver}"] == 1]
    H = nx.MultiDiGraph()
    xy = {int(r.node_id): (r.x, r.y) for r in nd.itertuples()}
    for n in sorted(set(seg.u.astype(int)) | set(seg.v.astype(int))):
        H.add_node(n, x=xy[n][0], y=xy[n][1])
    for r in seg.sort_values(["osm_way_id", "seg_index", "part"]).itertuples():
        H.add_edge(int(r.u), int(r.v), edge_uid=f"{ver}:{r.seg_uid}:f", seg_uid=r.seg_uid, length=float(r.length_m), osmid=int(r.osm_way_id))
        H.add_edge(int(r.v), int(r.u), edge_uid=f"{ver}:{r.seg_uid}:r", seg_uid=r.seg_uid, length=float(r.length_m), osmid=int(r.osm_way_id))
    if set(H.nodes) != set(Gseg.nodes):
        return False, "node sets differ"
    a = {d["edge_uid"]: (u, v, d["seg_uid"], round(d["length"], 9), d["osmid"]) for u, v, d in Gseg.edges(data=True)}
    b = {d["edge_uid"]: (u, v, d["seg_uid"], round(d["length"], 9), d["osmid"]) for u, v, d in H.edges(data=True)}
    if a != b:
        return False, f"edges differ ({len(set(a) ^ set(b))} uid differences)"
    if any(abs(Gseg.nodes[n]["x"] - H.nodes[n]["x"]) > 1e-9 or abs(Gseg.nodes[n]["y"] - H.nodes[n]["y"]) > 1e-9 for n in H.nodes):
        return False, "node coordinates differ"
    return True, f"{H.number_of_nodes()} nodes, {H.number_of_edges()} directed segment edges identical"


# =====================================================================================================
# Commit with rollback
# =====================================================================================================
def rollback_layers(added):
    if not added:
        return "nothing to roll back"
    code = ("import sys\nfrom osgeo import ogr\nds = ogr.Open(sys.argv[1], 1)\n"
            "names = sys.argv[2:]\nfor i in reversed(range(ds.GetLayerCount())):\n"
            "    if ds.GetLayerByIndex(i).GetName() in names:\n        ds.DeleteLayer(i)\nds = None\nprint('rolled back', names)\n")
    script = NET_DIR / "_rollback_tmp.py"
    script.write_text(code, encoding="utf-8")
    try:
        r = subprocess.run([str(OSGEO_PY), str(script), str(GPKG), *added], capture_output=True, text=True, timeout=300)
        return r.stdout + r.stderr
    finally:
        script.unlink(missing_ok=True)


def commit(T, staged, fp_before):
    added = []
    try:
        existing = set(pyogrio.list_layers(GPKG)[:, 0])
        if existing & set(MAIN_NEW_LAYERS):
            raise RuntimeError(f"target layers already exist: {existing & set(MAIN_NEW_LAYERS)}")
        for f in [*GRAPHML.values(), AUDIT_GPKG_NAME]:
            if (NET_DIR / f).exists():
                raise RuntimeError(f"{NET_DIR / f} already exists")
        for lyr in MAIN_NEW_LAYERS:
            df = T[lyr]
            if isinstance(df, gpd.GeoDataFrame):
                df.to_file(GPKG, layer=lyr, driver="GPKG", engine="pyogrio")
            else:
                pyogrio.write_dataframe(df, GPKG, layer=lyr, driver="GPKG")
            added.append(lyr)
        # verify main GPKG: old layers untouched, new layers identical to staged tables
        if fingerprint_existing() != fp_before:
            raise RuntimeError("existing layer fingerprints changed")
        for lyr in MAIN_NEW_LAYERS:
            back = pyogrio.read_dataframe(GPKG, layer=lyr)
            if len(back) != len(T[lyr]):
                raise RuntimeError(f"{lyr}: feature count mismatch after commit")
        for f in [*GRAPHML.values(), AUDIT_GPKG_NAME]:
            os.replace(staged / f, NET_DIR / f)
    except Exception as e:  # noqa: BLE001
        log("COMMIT FAILED:", e, "- rolling back:", rollback_layers(added))
        for f in [*GRAPHML.values(), AUDIT_GPKG_NAME]:
            if (NET_DIR / f).exists() and not (staged / f).exists():
                os.replace(NET_DIR / f, staged / f)
        raise


# =====================================================================================================
def main():
    t0 = time.time()
    build_id = time.strftime("%Y%m%dT%H%M%S")
    R = load_frozen_rules()
    tf, tinv = transformers()
    log("frozen rules OK:", R.RULE_VERSION, "| transformers:", tf.description, "/", tinv.description)
    man = json.loads((RAW_ROADS / "download_manifest.json").read_text(encoding="utf-8"))
    raw = (RAW_ROADS / "highways_raw.osm").read_bytes()
    if hashlib.sha256(raw).hexdigest() != man["sha256"]["highways_raw.osm"]:
        sys.exit("STOP: raw road checksum mismatch")
    cman = json.loads((RAW_CTX / "download_manifest.json").read_text(encoding="utf-8"))
    craw = (RAW_CTX / "response_raw.json").read_bytes()
    if hashlib.sha256(craw).hexdigest() != cman["sha256"]["response_raw.json"]:
        sys.exit("STOP: raw context checksum mismatch")
    raw_fp = {p.name: sha_file(p) for p in [RAW_ROADS / "highways_raw.osm", RAW_CTX / "response_raw.json"]}
    fp_before = fingerprint_existing()
    qgz_hash = sha_file(PROJECT / "qgis/nablus_health_access.qgz")

    buf = gpd.read_file(GPKG, layer="study_area_buffer_3km").geometry.union_all()
    sa = gpd.read_file(GPKG, layer="study_area").geometry.union_all()
    zones28 = {"study_area": sa, "buffer3km": buf, "extent": buf.buffer(1000)}
    for z in zones28.values():
        shapely.prepare(z)
    settle_union = gpd.read_file(GPKG, layer="context_settlements").geometry.union_all()
    shapely.prepare(settle_union)
    snapshot = man["osm_snapshot_timestamp"]

    log("build 1 ...")
    core = build_core(R, raw, zones28, settle_union, tf, tinv, snapshot)
    log("build 2 (reproducibility) ...")
    core2 = build_core(R, raw, zones28, settle_union, tf, tinv, snapshot)

    staged = NET_DIR / f"_staging_{build_id}"
    staged.mkdir(parents=True, exist_ok=False)
    G = {v: directed_simplified_graph(v, core["versions"][v]) for v in VERSIONS}
    Gseg = {v: directed_segment_graph(v, core["versions"][v]["P"], core["nodes"]) for v in VERSIONS}
    T = tables(core, json.loads(craw)["elements"], zones28, tf, snapshot, man["download_date"])
    for v in VERSIONS:
        ox.save_graphml(G[v], staged / GRAPHML[v])
    for lyr in AUDIT_LAYERS:
        T[lyr].to_file(staged / AUDIT_GPKG_NAME, layer=lyr, driver="GPKG", engine="pyogrio")
    assess = json.loads((QA_DIR / "step5_rule_assessment_DRAFT.json").read_text(encoding="utf-8"))

    log("validating ...")
    checks = validate(R, core, core2, T, G, Gseg, staged, zones28, tinv, assess)
    checks.append({"id": "V14a", "check": "Raw files unchanged", "expected": "identical",
                   "actual": all(sha_file(p) == raw_fp[p.name] for p in [RAW_ROADS / "highways_raw.osm", RAW_CTX / "response_raw.json"]),
                   "passed": all(sha_file(p) == raw_fp[p.name] for p in [RAW_ROADS / "highways_raw.osm", RAW_CTX / "response_raw.json"]),
                   "mandatory": True})
    failed = [c for c in checks if c["mandatory"] and not c["passed"]]

    # QA content (written to staging first)
    stats = {}
    for v in VERSIONS:
        V = core["versions"][v]
        comps = pd.DataFrame(V["comps"])
        stats[v] = {
            "physical_segments": len(V["P"]), "physical_edges_simplified": len(V["edges"]),
            "directed_edges_simplified": 2 * len(V["edges"]), "directed_edges_segment_graph": 2 * len(V["P"]),
            "nodes_simplified": len(V["node_rec"]), "nodes_segment_graph": len(V["adj"]),
            "physical_length_km": sum(p["length"] for p in V["P"]) / 1000,
            "physical_length_geodesic_km": sum(p["length_geod_m"] for p in V["P"]) / 1000,
            "directed_edge_length_km_NOT_road_length": 2 * sum(p["length"] for p in V["P"]) / 1000,
            "len_in_buffer3km_km": sum(p["len_buffer3km_m"] for p in V["P"]) / 1000,
            "len_in_study_area_km": sum(p["len_study_area_m"] for p in V["P"]) / 1000,
            "settlement_overlap_km_descriptive": sum(p["settlement_overlap_m"] for p in V["P"]) / 1000,
            "components": len(comps), "components_by_type": comps.comp_type.value_counts().to_dict(),
            "length_km_by_component_type": (comps.groupby("comp_type").length_m.sum() / 1000).round(3).to_dict(),
            "largest_component_km": comps.length_m.max() / 1000,
            "largest_component_share_pct": 100 * comps.length_m.max() / comps.length_m.sum(),
            "study_area_km_in_largest_component": float(comps.loc[comps.comp_type == "largest", "len_study_area_m"].sum() / 1000),
            "buffer3km_km_in_largest_component": float(comps.loc[comps.comp_type == "largest", "len_buffer3km_m"].sum() / 1000),
            "boundary_nodes": sum(1 for n in V["adj"] if n < 0),
            "keep_reasons": dict(Counter(r for x in V["keep"].values() for r in x.split("+"))),
            "access_status_km": {k: round(sum(p["length"] for p in V["P"] if p["access_status"] == k) / 1000, 3)
                                 for k in sorted({p["access_status"] for p in V["P"]})},
            "access_status_km_study_area": {k: round(sum(p["len_study_area_m"] for p in V["P"] if p["access_status"] == k) / 1000, 3)
                                            for k in sorted({p["access_status"] for p in V["P"]})},
            "walk_class_km": {k: round(sum(p["length"] for p in V["P"] if p["walk_class"] == k) / 1000, 3)
                              for k in sorted({p["walk_class"] for p in V["P"]})},
            "self_loops": sum(e["is_self_loop"] for e in V["edges"]),
            "physical_edges_with_parallel": sum(e["has_parallel"] for e in V["edges"]),
            "flags_km": {f: round(sum(p["length"] for p in V["P"] if p[f]) / 1000, 3)
                         for f in ("ped_caution", "access_uncertain", "surface_caution", "review_flag", "topology_review", "is_steps")},
        }
    cr = T["geometric_crossings_review"]
    qa = {"build_id": build_id, "rule_version": R.RULE_VERSION, "rules_sha256": FROZEN_RULES_SHA256,
          "osm_snapshot": snapshot, "disclaimer": DISCLAIMER,
          "length_accounting": "All km figures are PHYSICAL road length (each segment counted once). Directed graphs "
                               "store two edges per physical segment; directed length = 2 x physical and is never "
                               "reported as road length.",
          "network_stats": stats, "boundary_nodes_total": core["n_boundary_nodes"],
          "geometric_crossings_review": cr["category"].value_counts().to_dict() if len(cr) and "category" in cr else {},
          "context": {"road_barriers": len(T["road_barriers"]), "road_checkpoints": len(T["road_checkpoints"])},
          "validation_summary": {"total": len(checks), "passed": sum(c["passed"] for c in checks),
                                 "mandatory_failed": [c["id"] for c in failed]},
          "zone_vs_routing_note": "Zone statistics in step5_rule_assessment_DRAFT.json clip the network at the study-area "
                                  "or buffer edge; routing uses the full-extent graph, where pieces cut at those zone "
                                  "edges can connect through the surrounding area. Use the full-extent components "
                                  "(component_id) for routing; zone figures are descriptive only."}
    (staged / "step5_network_qa.json").write_text(json.dumps(qa, ensure_ascii=False, indent=2, default=str), encoding="utf-8")
    pd.DataFrame(checks).to_csv(staged / "step5_network_validation.csv", index=False, encoding="utf-8-sig")
    print(json.dumps(stats, indent=1, default=str))

    if failed:
        log(f"STOP: {len(failed)} mandatory checks failed - NOTHING committed. Staging kept at {staged}")
        for c in failed:
            log("   ", c["id"], c["check"], "| expected", c["expected"], "| actual", c["actual"])
        sys.exit(1)

    log("all mandatory checks passed - committing ...")
    commit(T, staged, fp_before)
    for f in ("step5_network_qa.json", "step5_network_validation.csv"):
        os.replace(staged / f, QA_DIR / f)
    outputs = {str(p.relative_to(PROJECT)): sha_file(p) for p in
               [NET_DIR / GRAPHML["strict"], NET_DIR / GRAPHML["inclusive"], NET_DIR / AUDIT_GPKG_NAME,
                QA_DIR / "step5_network_qa.json", QA_DIR / "step5_network_validation.csv"]}
    manifest = {"build_id": build_id, "rule_version": R.RULE_VERSION, "rules_sha256": FROZEN_RULES_SHA256,
                "inputs": {"highways_raw.osm": raw_fp["highways_raw.osm"], "response_raw.json": raw_fp["response_raw.json"]},
                "existing_layer_fingerprints_before_and_after": fp_before,
                "existing_layers_unchanged": fingerprint_existing() == fp_before,
                "qgis_project_unchanged_by_build": sha_file(PROJECT / "qgis/nablus_health_access.qgz") == qgz_hash,
                "new_main_gpkg_layers": {lyr: {"features": len(T[lyr]), "fingerprint": fingerprint_df(T[lyr])} for lyr in MAIN_NEW_LAYERS},
                "outputs_sha256": outputs,
                "environment": {"python": sys.version.split()[0], "osmnx": ox.__version__, "networkx": nx.__version__,
                                "shapely": shapely.__version__, "pyproj": pyproj.__version__, "proj": pyproj.proj_version_str,
                                "geopandas": gpd.__version__, "pyogrio": pyogrio.__version__,
                                "gdal": pyogrio.__gdal_version_string__},
                "transformations": [tf.description, tinv.description], "runtime_s": round(time.time() - t0, 1)}
    (QA_DIR / "step5_build_manifest.json").write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
    shutil.rmtree(staged)
    log(f"COMMITTED. build {build_id} in {time.time() - t0:.0f} s")


if __name__ == "__main__":
    main()
