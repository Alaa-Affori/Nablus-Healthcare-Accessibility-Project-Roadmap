# Phase 2 – Steps 2E–2I: terrain, walking time, coverage, sensitivity (method)

Run: 2026-12-14.
- **Scripts:**
  - `analysis/09_phase2_walking_time.py`: main script, project .venv.
  - `analysis/09a_dem_windows.py`: DEM reads; GDAL via QGIS/OSGeo4W Python, run automatically.
  - `analysis/10_phase2_charts.py`: charts; QGIS Python with matplotlib.
- **Outputs:**
  - `data/processed/phase2/nablus_walking_time.gpkg`
  - `data/processed/qa/step2efgh_validation.csv` (70/70 checks passed), `step2efgh_qa.json`, `step2h_scenario_summary.csv`, `step2g_time_summary.csv`, `step2efgh_manifest.json` (content fingerprints, script hashes)
- **Reused unchanged:** the frozen Phase 1 networks; the 2B–2D origins, facility classes and snap positions. Check G1 reproduces every approved 2D distance to < 1e‑11 m.

## 1. Elevation profiles and directional slope (2E)
- **Densifying the geometry:** each edge geometry is densified with `shapely.segmentize(…, 10 m)`. This keeps every original OSM vertex and adds points so that no piece exceeds 10 m (median 8.6 m).
  The `profile_subsegments` table keeps the lineage (`physical_edge_uid`, `seq`, `d0_m`, `d1_m`).
- **Elevation values:** taken by bilinear interpolation of FABDEM V1-2 (primary) and Copernicus GLO-30 (sensitivity) at pixel centres. Both are on the native 1″ grid (≈ 26 × 31 m), with AREA_OR_POINT = Point.
- **Sampling interval vs resolution:** the 10 m interval is not the DEM resolution. The bilinear surface adds no detail finer than about 30 m; within a cell, the 10 m grades show the DEM's own gradient.
- **Grade:** `s = Δz / Δx_h`, where Δx_h is the horizontal EPSG:28191 distance. The sign follows the direction of walking.
  - Forward (u→v) and reverse traversal of the same piece use +s and −s.
  - Total profile length equals `length_m` (< 1e‑8 m).
- **Bridges and tunnels** (0.32 km in Inclusive): the DEM shows the ground, not the deck or tube, so z is interpolated linearly between the DEM values at the edge's endpoints. These pieces are flagged.
- **Missing elevations:** none; all 353,136 samples are valid in both DEMs (check E1). If any were missing, the run would stop rather than guess.
- **No caps:**
  - Grades above 30 % are flagged (9.9 km), not capped.
  - Steps are flagged (2.9 km); no extra stair penalty is applied, so stairs are never penalised twice.
  - Places where |FABDEM − GLO-30| > 5 m are flagged (56 km).
  - The maximum |grade| is 81 %. This is DEM-derived and likely exaggerated on short pieces next to buildings or cliffs; it is flagged and remains in the model.

## 2. Walking-time models (2F)
- **Speeds** (Bohannon & Andrews 2011, *Physiotherapy* 97:182–189, mean normal gait speed by sex and decade):
  - **primary v = 1.35 m/s**, the median of the 10 sex × decade means for ages 20–69: 1.24–1.43 m/s;
  - **slower v = 0.94 m/s**, the slowest stratum (women 80–99 y).
  - The values were read from the table as reproduced by the University of Toronto iWalk guide. They match the extremes in the original abstract (143.4 and 94.3 cm/s); the full original paper was not accessed.
  - These are clinical gait speeds over short test distances. They are not observed speeds of urban walking with crossings, crowds or loads.
- **M2 (constant speed):** `t = network distance / v`. It uses the identical 2D routing (checks G1 and G2).
- **M3 (terrain-adjusted):** Tobler's hiking function (Tobler 1993, NCGIA TR 93-1, derived from Imhof's data), `f(s) = 6·exp(−3.5·|s + 0.05|)` km/h, normalised so that flat ground gives v:
  `v(s) = v · f(s)/f(0)`. A piece of horizontal length Δx takes `Δx · exp(3.5(|s+0.05| − 0.05)) / v`.
  - The units cancel: f(s)/f(0) is dimensionless, and f(0) = 5.04 km/h.
  - The fastest grade is −5 %, at 1.19 × v.
  - +10 % is 1.42× slower than flat; −10 % equals flat.
  - The original report text was not accessed. The equation is the standard published form (user-specified and consistent with secondary sources).
  - **This is a hiking-derived function. It is not validated for urban pedestrians in Nablus.**
- **Connectors** (the origin or facility point to its snap point) are assumed straight, flat connections at speed v, labelled as such, and identical in M2 and M3.
- **Splitting at virtual nodes** keeps distance and both directional times on every edge (check F3, error < 1e‑8). With flat terrain, the M3 weights equal the M2 weights (checks F4 and G2).
- **Not modelled:** surface, checkpoint, settlement, barrier and pedestrian-caution penalties.

## 3. Accessibility (2G)
- **Routing:** multi-source Dijkstra (SciPy) on the **reversed** directed graph, starting from facility leaf nodes. This gives the home → facility time. Connector length is added on the leaf arc.
  - The return direction uses the forward graph (facility → home).
  - A networkx computation on the unsplit network reproduces the result (120 sampled origin–category pairs, max difference 1.4e‑6 equivalent metres; check G5).
- **Denominators:**
  - Coverage at 5/10/15/30/60 min uses the **full population (199,805)**, including unsnapped and disconnected origins.
  - Mean, median and P90 use **reachable population only**. That population is reported in `population_reachable`.
- **Cumulative opportunities:** the number of facilities within 15 or 30 min (M3) per origin. This is a count of OSM facilities, not their capacity; no 2SFCA method is used.
- **Service areas:** network lines only. For each piece of an edge, the reachable stretch is found by inverting the cumulative directional time, which interpolates partial edges.
  - Each boundary time is exact to < 1e‑9 (check G6), and coverage lengths increase with the threshold.
  - No polygons or buffers are drawn.
- **Edge-effect flag:** distance from the origin to the extent boundary < 1.191 × M3 equivalent length. 1.191 = e^0.175 is the largest possible ratio of physical distance to equivalent length, so the flag is conservative.
- **"Underserved"** = the population-weighted top 10 % of M3 Inclusive time, or not reachable.
- **"Terrain disadvantage"** = the top 10 % of the M3 − M2 difference.
- These are relative analytical categories, not official adequacy labels. The thresholds 5–60 min are analytical (D11).

## 4. Sensitivity (2H)
Each scenario changes one factor relative to the primary scenario: M3, FABDEM, 1.35 m/s, GHS-POP, base snapping, baseline facilities, outbound direction.

| Scenario | What changes |
|---|---|
| M2 | constant speed instead of the terrain model |
| Slower speed | 0.94 m/s, for M2 and M3 |
| Return direction | facility → home |
| GLO-30 | Copernicus GLO-30 instead of FABDEM |
| WorldPop | WorldPop 2020 origins, scaled to PCBS 2020 and snapped with the same thresholds |
| Tighter snapping | Tukey inner fence Q3 + 1.5·IQR: origins 104.4 m, facilities 27.5 m |
| No snapping threshold | every nearest-edge snap accepted |
| All tagged facilities | every object tagged in the category, including duplicates and the 9 unverified "hospitals" |
| Strict vs Inclusive | runs for every scenario |

- **DEM-sensitive origins:** M3 differs by more than 10 % between the two DEMs.
- **Ambiguous snaps** (2D): reported as population counts.
- Results describe **scenario effects**. No confidence intervals are given, because no statistical error model is justified.

## 5. Data and limitations to remember
- **Mixed reference times:** population is for **2020** (PCBS official projections; latest year with locality figures *in the acquired PCBS file*). Network and facilities are OSM snapshots from **2026-12-13**.
  Newer PCBS locality figures were not found in the acquired data. This does not establish that none exist.
- **Error metric used to choose the population grid (Step 2B), exactly:**
  `Σ_l |G_l − PCBS_l| / Σ_l PCBS_l` over the 7 localities for 2020, where G_l is the area-weighted grid sum.
  Results: GHS-POP 13.9 %, WorldPop 30.0 %. This is a weighted absolute percentage error, also called WAPE.
- **Refugee camps:** both grids put 4–5 times too few people in the 4 camps. Scaling to PCBS fixes each camp's total, but the distribution *inside* a camp remains uncertain.
- **Facilities:**
  - existence comes from OSM; whether they are operating is unknown;
  - 9 "hospitals" were reclassified from their names;
  - duplicates were handled with flags (2B);
  - the 7 baseline hospitals do not cover specialised services or capacity.
- **Pedestrian access:** Strict and Inclusive assumptions come from OSM tags. Connectors are straight-line assumptions.
- **DEM:** about 30 m resolution; FABDEM is derived from GLO-30. Short steep pieces, steps and retaining walls are poorly represented.
- **Modeled accessibility does not establish actual safety, legal access, movement restrictions, or current healthcare availability.**

## References
- Bohannon RW, Andrews AW (2011). Normal walking speed: a descriptive meta-analysis. *Physiotherapy* 97(3):182–189. doi:10.1016/j.physio.2010.12.004
- Tobler W (1993). *Three presentations on geographical analysis and modeling.* NCGIA Technical Report 93-1, UC Santa Barbara (data from Imhof E., 1950, *Gelände und Karte*).
- Hawker L, et al. (2022). A 30 m global map of elevation with forests and buildings removed (FABDEM). *Environmental Research Letters* 17:024016.
- Haklay M (2010). How good is volunteered geographical information? *Environment and Planning B* 37(4):682–703.
- Copernicus DEM GLO-30 (ESA/Airbus); GHS-POP R2023A (European Commission JRC); WorldPop Global2 R2025A; PCBS locality population projections 2017–2021 (Nablus governorate). Details and licences: `docs/data_sources.md`.
