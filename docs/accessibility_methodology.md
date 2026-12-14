# Phase 2 – Steps 2B–2D: data audit, origins, snapping and baseline distance accessibility

Run: 2026-12-14 · scripts `analysis/08_phase2_baseline_access.py` (main, project .venv) and `analysis/08a_raster_windows.py`
(GDAL raster reads, run automatically with QGIS/OSGeo4W Python) · outputs `data/processed/phase2/nablus_accessibility.gpkg`,
`data/processed/qa/step2bcd_qa.json`, `step2bcd_validation.csv` (47/47 checks passed), `step2d_accessibility_summary.csv`,
`step2bcd_manifest.json`. Phase 1 networks, raw data and the main GeoPackage were verified unchanged (checks P1–P3).

**Scope:** distances only (EPSG:28191, metres). No walking speeds, times, slope, stair, checkpoint, barrier or settlement penalties.

## 2B – Data audit and selection
### Population
- PCBS official locality projections 2017–2021 (file `NablusE.html`, same table as `Nablus.xlsx`). Matching uses the 6-digit PCBS code, which is LOCCODE without the leading "11"; all 7 matched.
  No PCBS figures for later years were found, and PCBS is **not extrapolated**.
- Reference year **2020** is the latest year that has both official PCBS locality figures and both candidate grids (WorldPop R2025A, GHS-POP R2023A).
- Grid units: people per cell. NoData: WorldPop −99999 → 0; GHS has no NoData. Partial cells are area-weighted: each cell polygon is built from its corner coordinates with the explicit "Palestine 1923 to WGS 84 (1)" transformation and intersected with the localities in EPSG:28191. This assumes people are spread uniformly within a cell.
- Locality polygons do not overlap, and the 4 camps are holes in Nablus, so no cell piece is counted twice (B2, B4).
- **Selection:**
  - The criterion is the population-weighted absolute error of the 2020 grid locality sums against PCBS 2020.
  - Result: GHS-POP 13.9 %, WorldPop 30.0 %.
  - **Primary: GHS-POP 2020**, scaled within each locality to the PCBS 2020 total. **Alternative: WorldPop 2020**, scaled the same way.
  - Both grids **underestimate the four refugee camps by about 4–5 times** (ratio 0.17–0.24). Beit Wazan is overestimated (GHS 1.43; WorldPop 2.53).
  - Scaling to PCBS corrects the totals. The distribution *inside* each locality still comes from the grid.
- HRSL is excluded: it has no data over the extent (Step 2A).

### DEM (audit only; not used in 2D)
- FABDEM V1-2 and GLO-30 share the same 1″ grid (≈ 26 × 31 m), use EPSG:4326 horizontally and EGM2008 heights (from the product documentation; not stored in the files).
- There are 0 NoData cells in the network extent.
- Minimum in the extent: 29.67 m, at 35.3572 E, 32.2575 N (Jordan Valley side, inside the extent). Minimum in the study area: 148.8 m. Maximum: 937.3 m (Mt Ebal area).
- The earlier "2.8 m" value was QGIS band statistics over the whole 1° tile, which includes areas outside the extent. It does not occur inside the extent.
- FABDEM − GLO-30, study area: median −0.45 m, P5 −5.7 m, min −33.3 m; 31 % of cells differ by more than 2 m. FABDEM is lower where buildings and trees were removed.
  **This is a consistency check, not an independent accuracy validation:** FABDEM is derived from GLO-30.

### Facilities (182 = 171 Step 4 + 11 Step 2A margin candidates)
- **Category rules:**
  - hospital = `amenity=hospital` whose name was verified (`as_tagged`);
  - primary_care = clinic, doctors and healthcare=centre;
  - pharmacy;
  - dentist.
- **Unverified "hospitals" are reclassified from their name evidence (Step 4 field):**
  - health centre / dispensary → primary care;
  - ambulance / Red Crescent → emergency_ambulance;
  - administration, rehabilitation and elderly home → excluded from the baseline;
  - the unnamed polygon in D001 → unverified_hospital.
  These records are retained with `eligible_sensitivity=1` on their tagged category.
- The margin clinic named "مركز إسعاف" (ambulance centre) → emergency_ambulance. The margin laboratory (Kedumim, settlement_flag=1) → other, so it is not eligible. The settlement flag is descriptive only.
- **Duplicates:**
  - high and medium groups (D002, D003, D004, D006): one representative in the baseline, the most recent OSM edit;
  - low groups (D005, D007; 50–200 m apart): both kept;
  - every member stays in the table.
- `exists_in_osm`=1; `operational_status` = unknown, because OSM records that a facility exists, not that it is operating.
- **Baseline counts:** hospital 7, primary care 66, pharmacy 85, dentist 11.

## 2C – Origins and snapping
- **Origins:** one point per cell–locality piece (its centroid, or point-on-surface if the centroid falls outside). 4,905 primary origins and 5,318 alternative origins; both sum to exactly 199,805.
- Snapping is **edge-based**. The point is projected onto the nearest edge of each network separately. Snapped edges are split with virtual nodes on an **in-memory copy**; the frozen Phase 1 graph is never modified. Part lengths are proportional and conserve `length_m` (C1). Both directions are kept (C2).
- **Thresholds** come from the observed distances to the Inclusive network and are applied to both versions. They use the Tukey far-out fence (Q3 + 3·IQR):
  - origins: 160.8 m (≥ the cell half-diagonal of 60 m);
  - facilities: 41.8 m.
  Points beyond the threshold are `unsnapped`. Their population is kept and reported.
- **Ambiguity tolerance δ = 10 m** (documented assumption: OSM positional error of several metres).
  - A bridge or tunnel edge is replaced by a ground-level edge within δ (0 cases occurred).
  - `ambiguous_component` = candidate edges from different components within d_min + δ.
- **Connectors** are straight lines, recorded separately for origins and facilities. Total distance = origin connector + network distance + facility connector.

## 2D – Baseline accessibility
- **M0:** Euclidean distance to the nearest baseline facility in each category.
- **M1:** multi-source Dijkstra (SciPy) over the split copy, on the full network extent. No reconnection is added; an origin whose component has no facility is `unreachable_in_modeled_network`.
- **Detour ratio:** M1 ÷ Euclidean distance to the *same* facility. It is NaN and flagged when the Euclidean distance is under 1 m.
- **Edge-effect flag:** the distance from the origin to the network-extent boundary is less than its M1 distance.
- **Distance bands** (500 m, 1, 2, 3, 5 km) are descriptive and are **not time thresholds**.
- **"Poorly served"** = the population-weighted top decile of Inclusive distance, or not reachable.
- **"Restrictions matter"** = Strict at least 500 m longer than Inclusive, or reachable only in Inclusive.

## Limitations
- OSM completeness is unknown, and operational status is unknown.
- Population inside camps depends on a grid that underestimates them by about 4–5 times before scaling. The PCBS figures are 2020 projections.
- Origins are cell-piece points, so populations on footpaths without mapped access may be assigned to distant edges. The connector is not a mapped path.
- Results are distances, not times. Terrain is not considered.
