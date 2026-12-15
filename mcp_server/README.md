# Nablus Healthcare Accessibility – project MCP server (Phase 4.1)

This is our own **read-only** MCP server (12 tools: the 7 original tools plus 5 route tools added on 2026-12-15; the Phase 4.2 `search_documents` tool was removed the same day), built with Python and FastMCP from the official `mcp` SDK 1.30.0. It is separate from the QGIS MCP plugin. It answers healthcare-accessibility questions for the 7 PCBS localities of the Nablus study area. It reuses the approved Phase 1 and Phase 2 data and code unchanged, and computes **genuine new results** for any location, polygon, threshold or speed a user supplies.

## 1. Launch and test commands

All commands are run from the project folder `C:\Users\hp\Desktop\nablus-health-access`.

```powershell
# one-time: environment (adds mcp 1.30.0 + pytest 8.4.2 to the existing .venv; GIS pins unchanged)
uv pip sync requirements.txt --python .venv\Scripts\python.exe

# run the server (stdio transport; an MCP client normally starts it for you)
.venv\Scripts\python.exe -m mcp_server.server

# automated tests: 37 tests, real MCP client over stdio + reproduction of validated results (~30 s)
# route tools (reachable, shortest vs fastest, closures, straight vs network): 41 tests
.venv\Scripts\python.exe -m pytest tests\test_route_features.py -v
.venv\Scripts\python.exe -m pytest tests\test_mcp_server.py -v

# Arabic question bank through a real MCP client -> tests\results\mcp_client_transcript.json
.venv\Scripts\python.exe tests\mcp_client_session.py

# interactive inspection with the MCP Inspector (needs Node.js; optional)
npx @modelcontextprotocol/inspector .venv\Scripts\python.exe -m mcp_server.server

# regenerate derived tables (refuse to overwrite PCBS outputs; indicators are overwritten)
.venv\Scripts\python.exe analysis\11_import_pcbs.py
.venv\Scripts\python.exe analysis\12_phase4_indicators.py
```

**Client configuration.** `.mcp.json` in the project root registers the server for Claude Code and other MCP clients:

```json
{"mcpServers": {"nablus-health-access": {"command": ".venv\\Scripts\\python.exe",
  "args": ["-m", "mcp_server.server"], "cwd": "C:\\Users\\hp\\Desktop\\nablus-health-access"}}}
```

**Ollama / ollmcp** (roadmap suggestion): not used.
- Checked on 2026-12-14: Ollama is not installed (`~/.ollama/models` is empty), and `ollmcp` is not installed.
- The machine has 7.4 GB RAM, with about 1.0 GB free at check time, and 12 GB of free disk (96 % full).
- qwen3:8b needs about 5.2 GB of disk and about 6 GB of RAM, so it was **not downloaded**.
- The client tests use the official MCP SDK stdio client instead. This exercises the same protocol path an LLM client uses.

To try it later, where resources allow: `pip install ollmcp`, then `ollmcp --servers-json .mcp.json --model qwen3:8b`.

## 2. Files

| File | Role |
|---|---|
| `mcp_server/server.py` | FastMCP server; typed inputs (pydantic) and typed `ToolResponse` output schema; all tools annotated `readOnlyHint` |
| `mcp_server/service.py` | Tool logic and the common response envelope |
| `mcp_server/engine.py` | Data loading (read-only), dynamic snapping and routing, directional terrain weights, GeoJSON conversion |
| `mcp_server/tool_schemas.json` | Exported input and output JSON schemas of every tool |
| `analysis/11_import_pcbs.py` | Reproducible PCBS import, plus the locality crosswalk |
| `analysis/12_phase4_indicators.py` | A1 / A4 / A5 tables (`data/processed/phase4/`) |
| `tests/test_mcp_server.py`, `tests/mcp_client_session.py` | Tests and the MCP client harness; results go in `tests/results/` |

## 3. Tool inventory

Every response uses the same envelope:
- `status`
- `query` (the normalised query)
- `results`
- `units`
- `model`
- `network_version`
- `data_sources`
- `reference_dates`: population 2020 (PCBS); network and facilities 2026-12-13 (OSM)
- `assumptions`
- `limitations`
- `warnings`
- `error` (when it applies)
- `geojson`: a FeatureCollection in **EPSG:4326, lon/lat order**

All measurements are made in **EPSG:28191**, using the explicit transformation "Palestine 1923 to WGS 84 (1)".

| Tool | Inputs | Output |
|---|---|---|
| `list_layers` | – | Datasets used: file, feature count, CRS, date or source; spatial coverage |
| `find_facilities` | `categories`; one of: `point`+`radius_m`, `polygon`, `locality`; `distance_method` straight \| network_distance; `network_version`; `eligibility` | Count by category; list with name AR/EN, category, operator (or *unknown*), operating status (*unknown*), locality, straight and network distance; GeoJSON |
| `nearest_facility` | `point`, `category`, `method` straight \| network_distance \| walk_constant \| walk_terrain, `k`, `speed_m_s`, `network_version`, `include_routes` | Ranked list with all four measures per facility; snap information; **route geometries** split into origin connector, network, and facility connector |
| `service_area` | `category`, `threshold`, `unit` (min/m), `method`, `speed_m_s`, `network_version`, optional `locality`/`polygon`, `simplify_m` | **Actual reachable network lines** with partial edges interpolated (never a polygon); network km; covered, unsnapped and disconnected population |
| `coverage_gaps` | `category`, `threshold`, `unit`, `method`, `speed_m_s`, optional `locality`/`polygon`, `max_features` | Gap population and % (beyond threshold vs no network path vs unsnapped); gap origins; per-locality table; area of populated grid-cell pieces. `residential_area_dunam` = **null** (no residential polygons) |
| `pcbs_indicator` | `indicator` population \| population_change \| population_growth_pct; `locality` (name AR/EN or code), `year` / `year_from` / `year_to`; or a `polygon` | PCBS value, unrounded value, value type (projection), source URL. Polygon: a labelled grid-based 2020 **estimate** |
| `compare_routes` | `point`, `category` (default hospital), optional `facility` (fac_id or name), `network_version`, `speed_m_s`, `eligibility` | The **shortest** route (optimised for distance) and the **fastest** route (optimised for slope-adjusted Tobler time) to the same facility. Distance and both times are measured along **each route's own geometry**; `same_path` says whether they are identical; `difference` (m, min); two GeoJSON layers (`shortest`, `fastest`) |
| `network_segment` | `point` (a map click), `network_version`, `max_m` (default 30) | The walking-network segment nearest to the click (physical edge id, length, OSM highway type, geometry). Used to choose a segment for a closure; error `no_segment_near_click` if none within `max_m` |
| `closure_reroute` | `point`, `closed_edge_uid` or `closed_point`, `category`, optional `facility`, `method`, `speed_m_s`, `network_version` | **Hypothetical closure only.** The original route, then a route that avoids the segment in both directions, computed on a temporary copy (the shared network is never changed). `scenario_status`: rerouted \| unaffected \| no_alternative \| origin_cannot_connect \| destination_cannot_connect; change in distance and time; three GeoJSON layers (`closed_segment`, `original`, `alternative`) |
| `reachable_facilities` | `point`, `categories` (default primary_care + pharmacy), `threshold`, `unit` min \| m, `method`, `speed_m_s`, `network_version`, `max_routes`, optional `route_fac_id` | **Every** facility within the limit (found before any display limit), sorted by time, with type, both walking times, route distance along the drawn path, network and straight distance; `count_total`, `count_by_category`; routes for the first `max_routes` or only for `route_fac_id` |
| `compare_straight_network` | `point`, `category`, `network_version`, `speed_m_s`, `k` | Per facility: straight distance vs walking-network distance, difference, detour ratio; `nearest_by_straight`, `nearest_by_network`, `same_facility`, and the nearest **connected** facility when the straight-line nearest is disconnected in the modeled network; layers `network` and `straight` |
| `summarize_by` | `metric` facilities_per_10k \| facility_count \| population_2020 \| pct_population_within \| median_value \| gap_population; `category`; threshold settings | Ranked comparison of the 7 localities |

**Categories.** These four categories are accepted in English or Arabic:
- `hospital` (مستشفى)
- `primary_care` (عيادة / مركز صحي)
- `pharmacy` (صيدلية)
- `dentist` (طبيب أسنان) – supported by the server for the validated analysis, but not offered by the website

`eligibility="baseline"` uses the verified Phase 2 classes (169 facilities). `"all_tagged"` uses the OSM tags as they are (sensitivity).

**Methods**

| Method | Definition |
|---|---|
| `straight` | Euclidean distance in EPSG:28191 (M0) |
| `network_distance` | Shortest walking-network distance, including straight access connectors at both ends (M1) |
| `walk_constant` | M1 ÷ speed (M2) |
| `walk_terrain` | Directional Tobler on FABDEM profiles of about 10 m (M3) |

The default speed is 1.35 m/s, the median of the 20–69 y strata in Bohannon & Andrews 2011. Users can choose 0.3–2.5 m/s; 0.94 m/s is the documented slow reference.

**Snapping of new locations.** New locations use the approved Step 2C rule: nearest edge, a preference for ground level over bridges and tunnels, and a threshold of 160.8 m (origin Tukey fence). The location becomes a virtual point on that edge. Part costs to both ends are read from the validated cumulative directional profile, so slope direction is preserved for arbitrary positions.

**Robustness.** Each of these cases returns an explicit `status` and no invented value:

| Status | Situation |
|---|---|
| `outside_coverage` | Location outside the modeled coverage |
| `unsnapped_location` | Location farther than 160.8 m from the walking network |
| `no_reachable_facility` | Location disconnected in the modeled network |
| `no_results` | No mapped facilities match |
| `ambiguous_facility` / `unknown_facility` | A facility name matches several facilities / none (route tools) |
| `no_segment_near_click` | No walking-network segment within `max_m` of the click (closure selection) |
| `unsnapped_location` from `route_to_facility` | A place resolved from text lies more than 160.8 m from the walking network |

**Caching.** `service_area`, `coverage_gaps` and `summarize_by` results are kept in an in-memory LRU cache (64 entries) keyed by **all** arguments. Any change (network, speed, threshold, category, area) is a new key and is recomputed; `tests/test_route_features.py` checks this.
| `unsupported_category` | Category is not modeled; an OSM keyword search shows whether anything at all is mapped |
| `invalid_geometry` | Polygon is invalid; it is not repaired automatically |
| `invalid_parameters` | Parameters are invalid or contradictory |
| `year_not_available` | Year outside the acquired 2017–2021 PCBS table |
| `unsupported_indicator` | Indicator not available |
| `unknown_locality` | Locality not in the PCBS table (e.g. neighbourhoods such as Rafidia) |
| `internal_error` | Unexpected server error |

Schema violations, such as a negative radius or a longitude of 999, are rejected by the server's input validation before any calculation.

### Location tools (added 2026-12-15, total 14 tools)

| Tool | Input | Output |
|---|---|---|
| `resolve_location` | `question` (full chat text) **or** `name`; optional `near_street` (street place_id) | roles `origin` / `destination` / `target` (+ `origin_kind` self / trip), each with `status` = resolved / ambiguous / needs_detail / unknown / outside_coverage, the place (name_ar, name_en, kind, lon, lat, source, osm_ref, match_method, confidence, approximate, nearest street, locality) and `options` / `suggestions`; `residual` = the question without the location clause; GeoJSON markers `resolved_*`. Deterministic, offline (`data/processed/places/place_index.gpkg`, cached in memory) |
| `route_to_facility` | `point`, `facility` (fac_id or name), `method` walk_terrain / walk_constant, `network_version`, `speed_m_s`, `origin_label` | walking route to that one facility: distance, terrain and constant-speed minutes, straight-line distance, snap distances, route GeoJSON (same functions as `nearest_facility`) |

## 4. Validation (see `tests/results/`)

- **Dynamic engine vs. the validated Phase 2 layers.** All 4,905 origins × 2 networks × 4 categories reproduce:
  - stored M1 within 5×10⁻⁷ m;
  - stored M3 within 2×10⁻⁸ min;
  - identical nearest facility and identical disconnected/unsnapped pattern.
- **Arbitrary user points.** 15 random points placed at origin coordinates were snapped and routed afresh, and reproduce the stored M3 time and facility.
- **Service areas.** All 40 stored network service areas (Strict and Inclusive × 4 categories × 5 thresholds) are reproduced within 0.001 km.
- **Coverage.** % covered and gap % match `step2g_time_summary.csv` within 0.01 percentage points, for the study area and for each locality.
- **Independent QGIS checks**, run in the running QGIS 3.x application with its own engines:
  - pharmacies within 500 m: 14 (MCP 14); within 800 m: 22 (MCP 22);
  - drawn-polygon counts: hospital 2, primary care 15, pharmacy 19, dentist 4 (identical);
  - St Luke's Hospital straight-line distance: 311.1 m (identical);
  - QGIS `native:shortestpathpointtopoint` on the Inclusive network: 364.0 m. Adding the 30.6 m and 12.4 m connectors gives 406.9 m, identical to the MCP network distance;
  - origin population sum: 199,805 (= PCBS 2020).

## 5. Limitations

- **Reference dates differ.** Population is the **PCBS 2020 projection**. The network and facilities are **2026-12-13 OSM snapshots**. Locality values exist only for 2017–2021 in the acquired table. 2022–2026 values are not available and are never extrapolated. A newer PCBS 2017–2026 table was not acquired; this does not mean it does not exist.
- **Facilities.** OSM records existence, not operation: operating status is unknown. Operator is tagged for only 1 of 169 baseline facilities, and the rest are reported as unknown. Counts are not capacity. No `emergency=*` tags and no dialysis facilities are mapped.
- **Walking only.** There is no driving or transit model (roadmap Q5 is answered for walking only).
- **Coverage gaps (A4)** are population and population origins (GHS-POP 2020 grid pieces scaled to PCBS 2020). They are **not residential land**. No GeoMOLG or residential polygons were acquired, so `residential_area_dunam` is null. Camp populations are underestimated 4–5× by the grids before scaling.
- **Not modeled.** Age structure (65+), households, land use and planned zones are not in the acquired data.
- **Modeled access.** Connectors are assumed straight and flat. Tobler (1993) is a hiking function and is not locally validated. Modeled access is not evidence of actual safety, legal access, movement restrictions or service availability. "Disconnected in the modeled network" is a data/model statement only.
- **Facilities per 10,000 (A5)** counts facilities inside each locality polygon only. 52 baseline facilities lie in the 3 km ring and also serve residents.
- **Large responses.** Full-resolution service-area geometry can be large (e.g. primary care at 15 min = 503 km of lines, about 1.7 MB JSON). Use `simplify_m` (display only) or `include_geometry=false` for chat clients.
