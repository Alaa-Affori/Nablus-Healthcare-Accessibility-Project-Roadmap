# Walking network methodology (Phase 1, Step 5b)

Built 2026-12-13 by `analysis/06_build_walk_networks.py`. Build id `20261213T163852`.
Pedestrian rules: **draft-3.1, frozen**. The rules live in `analysis/05c_pedestrian_rules_assessment.py`, SHA-256 `2fd83fc9…0111`.
OSM snapshot: 2026-12-13T11:24:21Z.

> **Disclaimer.** Neither network proves pedestrian safety, legal access or real-world accessibility today. A missing OSM access tag means the access is *uncertain*. "Inferred" access is an assumption based on road class and needs local checking. Almost all Strict length (1,229.7 of 1,233.0 km) relies on inferred access. Checkpoints, settlements and barriers are context only. They never change connectivity.

## 1. Two versions

| | Strict | Inclusive |
|---|---|---|
| Content | Footways, paths, pedestrian streets, steps; local streets; alleys and general service roads; collectors (secondary/tertiary); major roads and tracks **only** with explicit foot permission | Everything in Strict, plus: primary/trunk without pedestrian info (`ped_caution`); tracks (`surface_caution`); driveways, parking aisles and drive-throughs (`access_uncertain`); `highway=road` (`access_uncertain`) |
| Excluded from both (102 ways) | Not a route (73), explicit prohibition (14), access unverified (6), existence unverified ("plan no. 901/8/1", 9) | same |

The full rule table, the special cases (E1–E3, P1–P2, R1–R11, S1–S7) and the test cases are in `05c`. Their results are in `data/processed/qa/step5_rule_assessment_DRAFT*.{json,csv}`.

## 2. Construction

1. The raw XML checksum is checked against the download manifest. The frozen rule-file hash and `RULE_VERSION` are checked, and the 50 rule tests must pass. If any check fails, the build stops.
2. Each way is classified with the frozen `classify()`. Pedestrian travel is treated as **two-way**: `oneway` (513 ways) is ignored for walking, and no `oneway:foot`, `foot:forward` or `foot:backward` tags exist.
3. Nodes are projected with the explicit transformation "Palestine 1923 to WGS 84 (1)" to **EPSG:28191**. There is no ballpark fallback.
4. Every consecutive node pair of an eligible way becomes one physical **segment**, with `seg_uid = "<way>:<index>"`.
5. **Exact clipping** to the network extent (3 km buffer + 1,000 m), done in EPSG:28191:
   - A crossing point becomes a synthetic boundary node with a negative ID. Each such node belongs to one way only.
   - Clipped parts get `seg_uid = "<way>:<index>:p<j>"`.
   - **Connections exist only at shared original OSM node IDs.** Nothing is ever joined by coordinate coincidence or proximity.
6. Lengths:
   - `length` / `length_m` = planar length in EPSG:28191, in metres. This is the OSMnx-compatible `length`.
   - `length_geod_m` = geodesic length, kept as a check only. Planar length is +0.0016 % longer.
7. Descriptive zone attributes:
   - `len_study_area_m` and `len_buffer3km_m` = exact intersection lengths.
   - `settlement_overlap_m` = length inside the **union** of `context_settlements`. The union is used so overlapping polygons are not double-counted. This attribute is **descriptive only**: it never affects eligibility, connectivity or cost.
8. Graphs are NetworkX `MultiDiGraph` objects. Every physical edge is stored as **two directed edges**:
   - `edge_uid = <physical_edge_uid>:f` and `:r`
   - `direction`, `reversed`, and `oneway=False`
   - `node_path`, `seg_uids` and geometry follow each edge's own direction
   - `osmid` = the OSM way ID (an integer)

## 3. Simplification (custom; OSMnx used only as a cross-check)

The plan was to use OSMnx `simplify_graph`. Reading its source (OSMnx 2.2.0) showed it would break several safeguards:

- It keeps only the first of several parallel edges between interstitial nodes.
- It merges differing attributes into unordered sets, so the segment order is lost.
- It removes isolated rings by default.
- It keeps a node if `node_attrs_include` is non-null, even when the value is False or 0.

So simplification is done by transparent chain merging:

- A node is **kept** if it is:
  - a junction (degree ≥ 3) or a dead end (degree 1)
  - an extent-boundary node
  - a tagged OSM node (crossing, barrier, military…)
  - the first or last node of a way
  - a node where any of these differ: way, highway, service, surface, or any decision attribute
- A chain runs between kept nodes **inside one OSM way only**, in the OSM way direction.
  - Ordered `seg_uids` and the `node_path` are stored.
  - Lengths and zone lengths are summed.
- Self-loops, parallel edges and closed rings are preserved:
  - Strict: 5 self-loops, 116 edges with a parallel edge.
  - Inclusive: 12 self-loops, 130 edges with a parallel edge.
- Cross-check: OSMnx `simplify_graph` was run with `keep_node` set **only** on kept nodes, `remove_rings=False` and `edge_attrs_differ`. It returned exactly the same kept nodes, physical edge count and length.

## 4. Components (topology only)

- Components are computed by union-find over shared node IDs on the **full extent**. Every component is kept and nothing is reconnected.
- `component_id` runs C0001… in order of decreasing length. `comp_type` is one of `largest`, `other_touches_extent_boundary` or `other_interior`.
- "Touches the extent boundary" is a description only. It does not prove that clipping caused the disconnection.
- Parts outside the largest component are "disconnected in the modeled network". They are **not** proven unreachable: missing OSM ways or junctions are likely causes.

## 5. Results

All lengths below are physical lengths: each segment is counted once. Directed length = 2 × physical length, and it is never reported as road length.

| | Strict | Inclusive |
|---|---|---|
| Physical segments | 62,992 | 77,655 |
| Simplified physical edges / directed edges | 9,671 / 19,342 | 11,450 / 22,900 |
| Simplified nodes (segment-graph nodes) | 7,776 (61,097) | 8,988 (75,193) |
| Length, full extent (km) | 1,232.98 | 1,592.63 |
| …in 3 km buffer / study area (km) | 1,031.76 / 419.00 | 1,273.73 / 453.69 |
| Components | 105 | 36 |
| Largest component | 957.94 km (77.7 %) | 1,582.73 km (99.4 %) |
| Other: touches boundary / interior | 34 comps, 182.54 km / 70 comps, 92.50 km | 27 comps, 8.66 km / 8 comps, 1.23 km |
| Study-area length in largest component | 412.17 km of 419.00 | 453.43 km of 453.69 |
| Boundary clip nodes | 120 | 186 |
| Access status (km) | explicit 3.26, inferred 1,229.72 | explicit 3.26, inferred 1,501.23, uncertain 88.14 |
| Settlement overlap (descriptive, km) | 77.01 | 81.35 |

**Zone statistics vs routing.** The draft-3.1 zone figures cut the network at the study-area edge. For example, the study area has 54 Strict components when clipped there. Routing uses the full-extent graph, so pieces that are separate inside the study area can connect through the surrounding area. Use `component_id` for routing questions.

## 6. Validation (40 checks, all passed)

Details are in `data/processed/qa/step5_network_validation.csv`. The checks cover:

- Strict ⊂ Inclusive; no excluded or prohibited ways; special cases; R11 (14) and R7 (26)
- valid and positive geometries; no invented nodes; boundary nodes of degree 1
- components identical before and after simplification
- length conserved overall and per component; directed length = 2 × physical
- `edge_uid` unique; every segment exactly once; direction lineage; routing equivalence (max difference 8e-11 m)
- OSMnx cross-check
- **EPSG:28191 vs approved WGS84 clipping:** same components (105 / 36), same boundary endpoints (120 / 186), no partition splits or merges, and geodesic km equal to 0.001 km
- every eligible in-extent way present; settlement union
- reproducibility (two builds identical); GraphML round trip; lossless reconstruction of the segment graph from the audit GPKG
- raw files and Step 3/4 layers unchanged

Post-commit tests: `tests/test_walk_network.py`, 30/30 passed.

## 7. Loading the graphs

```python
import importlib.util
spec = importlib.util.spec_from_file_location("b06", "analysis/06_build_walk_networks.py")
b06 = importlib.util.module_from_spec(spec); spec.loader.exec_module(b06)
G = b06.load_walk_graph("data/processed/networks/walk_inclusive_28191.graphml")
```

`load_walk_graph` passes explicit `node_dtypes` and `edge_dtypes`. Without them, OSMnx returns custom integer attributes as text, and turns `osm_tags_json` from text into a dict.

## 8. Limitations

- OSM completeness: sidewalks are mostly not mapped separately, and crossings and informal paths are incomplete. Some junctions may be missing: 16 geometric crossings have no shared node (9 tagged as grade-separated, 7 to review). None were connected.
- Access is inferred for > 99 % of Strict length. Legal and real-world access, safety, lighting, traffic and gradient are not modelled.
- Checkpoints (5), barriers (32) and closures are context only. Closures and movement restrictions that change over time are not represented.
- Not modelled: intersecting roads beyond the 1 km routing margin; route options outside the extent.
- No speeds, travel times, slope, stairs or barrier costs, facility snapping or accessibility measures yet.
- The 26 R7 closed ways and 14 R11 ways are review lists. None were edited.
- Planar EPSG:28191 lengths differ from geodesic lengths by +0.0016 %.
