"""
READ-ONLY audit of the zone-clipping connectivity method in analysis/05c_pedestrian_rules_assessment.py.

Compares, per zone and scenario:
  A) current method  - zone_pieces(): runs of consecutive OSM nodes lying inside the zone
  B) exact method    - every segment (node pair) is clipped to the zone polygon; boundary intersection points
                       become new endpoints that belong ONLY to their own way (OSM ways connect only at shared
                       node IDs, so two ways that merely cross the boundary at the same spot are not joined)
Reads the raw OSM file and two GeoPackage layers; writes NOTHING.

Run: .venv\\Scripts\\python.exe tests\\audit_zone_clipping.py
"""
import importlib.util
import sys
import xml.etree.ElementTree as ET
from collections import Counter, defaultdict
from pathlib import Path

import geopandas as gpd
import numpy as np
import shapely
from pyproj import Geod

sys.stdout.reconfigure(encoding="utf-8")
PROJECT = Path(__file__).resolve().parents[1]
spec = importlib.util.spec_from_file_location("rules", PROJECT / "analysis/05c_pedestrian_rules_assessment.py")
R = importlib.util.module_from_spec(spec)
spec.loader.exec_module(R)
GEOD = Geod(ellps="WGS84")


def old_node_run_pieces(ways, inside, coords, geod):
    """The REPLACED draft-3 method (kept here only for comparison): runs of consecutive inside nodes."""
    pieces = []
    for w in ways:
        run = []
        for r in w["refs"] + [None]:
            if r is not None and inside[r]:
                run.append(r)
                continue
            if len(run) >= 2:
                pieces.append((w["id"], run, geod.line_length([coords[n][0] for n in run], [coords[n][1] for n in run]) / 1000))
            run = []
    return pieces


gpkg = PROJECT / "data/processed/nablus_health.gpkg"
tr = R.explicit_transformer()
to_wgs = lambda g: shapely.transform(g, lambda x, y: tr.transform(x, y), interleaved=False)  # noqa: E731
buf28 = gpd.read_file(gpkg, layer="study_area_buffer_3km").geometry.union_all()
sa28 = gpd.read_file(gpkg, layer="study_area").geometry.union_all()
zones = {"study_area": to_wgs(sa28), "buffer3km": to_wgs(buf28), "extent": to_wgs(buf28.buffer(1000))}
for z in zones.values():
    shapely.prepare(z)

root = ET.parse(PROJECT / "data/raw/osm/2026-12-13/roads/highways_raw.osm").getroot()
coords = {n.get("id"): (float(n.get("lon")), float(n.get("lat"))) for n in root.iter("node")}
ways = []
for w in root.iter("way"):
    t = {g.get("k"): g.get("v") for g in w.iter("tag")}
    refs = [nd.get("ref") for nd in w.iter("nd")]
    ways.append({"id": w.get("id"), "t": t, "refs": refs, **R.classify(t, len(refs) > 2 and refs[0] == refs[-1])})

# ---- the real track(s) with explicit permission ------------------------------------------------------
print("== Tracks with explicit pedestrian permission (rule S6a)")
for w in ways:
    if w["t"].get("highway") == "track" and R.explicit_permission(w["t"]):
        line = shapely.LineString([coords[r] for r in w["refs"]])
        where = [z for z, p in zones.items() if shapely.intersects(line, p)]
        print(f"  way/{w['id']} tags={w['t']}\n    -> {w['filter_reason']} | {w['access_status']} | strict={w['in_strict']} "
              f"inclusive={w['in_inclusive']} surface_caution={w['surface_caution']} | length "
              f"{GEOD.geometry_length(line):.0f} m | zones: {where or 'outside all zones'}")

# ---- segment table ----------------------------------------------------------------------------------------
seg_way, seg_a, seg_b = [], [], []
for wi, w in enumerate(ways):
    for a, b in zip(w["refs"][:-1], w["refs"][1:]):
        seg_way.append(wi); seg_a.append(a); seg_b.append(b)
seg_way = np.array(seg_way)
segs = shapely.linestrings([[coords[a], coords[b]] for a, b in zip(seg_a, seg_b)])
ids = list(coords)
xs = np.array([coords[i][0] for i in ids]); ys = np.array([coords[i][1] for i in ids])
print(f"\n{len(ways)} ways, {len(segs)} segments")


def exact_pieces(zone, inside, sel_mask):
    """Clip each selected segment to the zone. Returns pieces [(way_id, [u, v], km)] + diagnostics."""
    within = shapely.within(segs, zone)
    inter = shapely.intersects(segs, zone)
    pieces, diag = [], Counter()
    for k in np.nonzero(sel_mask & inter)[0]:
        a, b = seg_a[k], seg_b[k]
        wid = ways[seg_way[k]]["id"]
        ia, ib = inside[a], inside[b]
        if within[k]:
            pieces.append((wid, [a, b], GEOD.geometry_length(segs[k]) / 1000)); continue
        if ia and ib:
            diag["both_nodes_inside_but_segment_leaves_zone"] += 1
        elif ia or ib:
            diag["one_node_inside_crossing_boundary"] += 1
        else:
            diag["both_nodes_outside_segment_passes_through"] += 1
        parts = [p for p in shapely.get_parts(shapely.intersection(segs[k], zone)) if p.geom_type == "LineString"]
        for j, p in enumerate(parts):
            ends = []
            for c in (p.coords[0], p.coords[-1]):
                if ia and np.allclose(c, coords[a], atol=1e-12, rtol=0):
                    ends.append(a)
                elif ib and np.allclose(c, coords[b], atol=1e-12, rtol=0):
                    ends.append(b)
                else:
                    ends.append(f"BND:{wid}:{k}:{j}:{len(ends)}")   # boundary point - belongs to this way only
            pieces.append((wid, ends, GEOD.geometry_length(p) / 1000))
            diag["clipped_parts_created"] += 1
    return pieces, diag


def partition_compare(pa, pb):
    """How do components of method A map onto method B (over OSM nodes present in both)?"""
    _, ra, _ = R.components(pa)
    _, rb, _ = R.components(pb)
    common = set(ra) & set(rb)
    a2b, b2a = defaultdict(set), defaultdict(set)
    for n in common:
        a2b[ra[n]].add(rb[n]); b2a[rb[n]].add(ra[n])
    return {"A_components_split_in_B": sum(1 for v in a2b.values() if len(v) > 1),
            "B_components_merging_several_A": sum(1 for v in b2a.values() if len(v) > 1),
            "osm_nodes_only_in_A": len(set(ra) - set(rb)), "osm_nodes_only_in_B": len(set(n for n in rb if not str(n).startswith("BND")) - set(ra))}


scen = {"strict": np.array([ways[i]["in_strict"] == 1 for i in seg_way]),
        "inclusive": np.array([ways[i]["in_inclusive"] == 1 for i in seg_way])}
for z, poly in zones.items():
    inside = dict(zip(ids, shapely.contains_xy(poly, xs, ys)))
    print(f"\n== ZONE {z}")
    for name, mask in scen.items():
        sel_ways = [w for w in ways if w[f"in_{name}"]]
        cur = old_node_run_pieces(sel_ways, inside, coords, GEOD)
        ex, diag = exact_pieces(poly, inside, mask)
        cs, _, _ = R.components(cur)
        es, _, _ = R.components(ex)
        exact_clip_km = sum(GEOD.geometry_length(shapely.intersection(shapely.LineString([coords[r] for r in w["refs"]]), poly))
                            for w in sel_ways) / 1000
        # single-node runs dropped by the current method
        single = 0
        for w in sel_ways:
            flags = [inside[r] for r in w["refs"]]
            for i, f in enumerate(flags):
                if f and (i == 0 or not flags[i - 1]) and (i == len(flags) - 1 or not flags[i + 1]):
                    single += 1
        print(f"  [{name}]")
        print(f"    current : components {cs['components']:4d}  largest {cs['largest_component_km']:8.2f} km "
              f"({cs['largest_share_pct']}%)  total {cs['total_km']:8.2f} km  under1km {cs['components_under_1km']}")
        print(f"    exact   : components {es['components']:4d}  largest {es['largest_component_km']:8.2f} km "
              f"({es['largest_share_pct']}%)  total {es['total_km']:8.2f} km  under1km {es['components_under_1km']}")
        print(f"    exact total vs clipped-length check: {es['total_km']:.3f} vs {exact_clip_km:.3f} km")
        print(f"    segment diagnostics: {dict(diag)}; single-node runs dropped by current method: {single}")
        print(f"    partition current(A) vs exact(B): {partition_compare(cur, ex)}")
print("\nRead-only audit finished; nothing was written.")
