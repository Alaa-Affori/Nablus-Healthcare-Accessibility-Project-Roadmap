# Walking access to healthcare in Nablus – Phase 2 research findings (2026-12-14)

**Study area:** 7 PCBS localities, 199,805 residents in 2020: Nablus city, Zawata, Beit Wazan and the camps 'Ein Beit el Ma, 'Askar al Qadeem, 'Askar al Jadeed and Balata.
**Network:** OSM walking networks, full routing extent.
**Facilities (baseline):** 7 hospitals, 66 primary care, 85 pharmacies, 11 dentists.
**Model:** home → facility; terrain-adjusted M3 (Tobler, FABDEM, 1.35 m/s) unless stated.
**Method:** `docs/walking_time_methodology.md`. Validation: 70/70 checks (2E–2H) and 47/47 (2B–2D).

## Key results (Inclusive network; coverage uses the full population)
| Category | Median (min) | P90 (min) | ≤ 5 | ≤ 10 | ≤ 15 | ≤ 30 | ≤ 60 min |
|---|---|---|---|---|---|---|---|
| Hospital | 25.4 | 55.2 | 5.6 % | 20.7 % | 31.3 % | 57.4 % | 94.5 % |
| Primary care | 9.3 | 18.7 | 24.1 % | 54.2 % | 80.6 % | 98.4 % | 99.9 % |
| Pharmacy | 7.1 | 20.3 | 35.2 % | 63.4 % | 79.4 % | 98.9 % | 99.9 % |
| Dentist | 17.0 | 35.6 | 8.0 % | 26.3 % | 42.9 % | 79.4 % | 99.7 % |

- Medians and P90 are for the reachable population. Disconnected in the modeled network: 0.12 % (Inclusive), 0.60 % (Strict). Unsnapped: 0.01 % / 0.06 %.
- The time thresholds are analytical, not adequacy standards.

## Findings
1. **Primary care and pharmacies are within walking reach for most residents; hospitals are not.** About 4 in 5 people live within 15 min of primary care, but only 31 % live within 15 min of a hospital. All 7 baseline hospitals are in the western and central city.
2. **The refugee camps have the largest gap between primary care and hospital access.** 'Askar al Jadeed (median 60.9 min), 'Askar al Qadeem (52.5) and Balata (40.8) are the farthest from hospitals, yet within 3.5–8.7 min of primary care.
   - For hospitals, the whole 'Askar al Jadeed camp falls in the underserved top decile.
   - Zawata and Beit Wazan are the least served for primary care (medians 20.3 and 22.4 min) and dentists (52.9 and 26.7 min).
3. **Terrain adds a modest median delay but a large local one.** M3 is about 8 % slower than M2 at the median, which is +2.5 min for hospitals and +0.6 min for primary care.
   - It reaches +16 to +19 min for some origins on the slopes of Mt Ebal and Mt Gerizim.
   - Terrain changes the nearest facility for 10,920 people (hospital) and 14,268 (primary care).
   - Hospital coverage within 30 min falls from 61.8 % (M2) to 57.4 % (M3).
4. **Travel direction matters on slopes.** Return trips (facility → home) differ from outbound trips by up to ±4–5 min (P10/P90, hospitals), because uphill and downhill legs swap.
5. **Strict vs Inclusive changes local access, not city averages.** Medians are identical within 0.2 min. Strict leaves 0.60 % of the population disconnected (Inclusive 0.12 %) and adds minutes in specific neighbourhoods (map 6).
6. **The dominant uncertainty is walking speed.** At 0.94 m/s, hospital coverage within 30 min drops to 42.8 % and primary care within 15 min to 57.0 %.
   - Next is facility eligibility for hospitals: counting all 17 tagged "hospitals" (including ambulance stations, an administration office and an elderly home) gives 67.0 % within 30 min instead of 57.4 %. This shows how strongly results depend on verifying OSM hospitals.
   - The population grid (WorldPop) lowers hospital coverage within 30 min to 51.9 %.
   - DEM choice (GLO-30), snapping thresholds and direction change medians by ≤ 1 min, except tighter snapping, which leaves 1.1 % of people (hospitals) as unsnapped.
   - The least-served locality is the same in almost all scenarios: 'Askar al Jadeed for hospitals, Zawata for pharmacies and dentists.

## Caveats
- Population is for 2020; network and facilities are 2026 snapshots.
- Camp populations within each camp are uncertain.
- Whether facilities are operating is unknown.
- Connectors are assumptions.
- The Tobler function is not validated for local urban walking.
- These results do not establish safety, legal access, movement restrictions or service availability.

## Outputs
- **Maps** (`outputs/maps/`):
  - `phase2_map1_terrain_slope.png` … `phase2_map8_sensitivity_uncertainty.png`
  - `phase2_baseline_accessibility.png` (2D)
- **Charts** (`outputs/charts/`): `phase2_coverage_curves.png`, `phase2_sensitivity.png`
- **Tables:** `data/processed/qa/step2g_time_summary.csv` (per locality), `step2h_scenario_summary.csv`
- **Data:** `data/processed/phase2/nablus_walking_time.gpkg`
- **QGIS:** `qgis/nablus_health_access.qgz`, 6 new groups and layouts `Phase2_Map1…Map8`
