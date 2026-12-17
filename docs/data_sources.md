# Data sources, processing and limitations

Project: Nablus Healthcare Accessibility (GIS + MCP + RAG + PCBS)
Working CRS for all spatial calculations: **EPSG:28191 – Palestine 1923 / Palestine Grid**

---

## 1. Administrative boundaries – PCBS localities (Phase 1, Step 3)

### 1.1 Source

| Item | Value |
|---|---|
| Publisher | Palestinian Central Bureau of Statistics (PCBS) |
| Dataset | "تجمعات فلسطين _ Localities Palestine" (ArcGIS Online hosted feature service) |
| ArcGIS item | `409614954a094c43ab5074ffa37bee3d` (owner account `ishuaibi_PCBS`) |
| Layer URL | https://services8.arcgis.com/x3OYmfTujNHGdoex/arcgis/rest/services/Localities_Palestine/FeatureServer/36 |
| Item last modified | 2023-09-05 (UTC) |
| Total features in service | 619 locality polygons (State of Palestine) |
| Native CRS of service | EPSG:3857 (Web Mercator, wkid 102100) |
| Fields | `OBJECTID, REGIONCODE, DISTCODE, GOVCODE, LOCCODE, NAMEAR, NAMEEN, NOTES` |
| Licence | **None stated** on the item (no licence, no description, no access information) |
| Access date | **2026-12-13** (10:15:47 UTC) |
| Download method | ArcGIS REST `query` with `where=LOCCODE IN (...)`, script `analysis/01_download_pcbs_localities.py` |

How it was found: a 2023 OpenStreetMap Community thread pointed to a PCBS "Spatial Data Download Hub"; that hub link now returns 404. The same dataset was located through ArcGIS Online search. The PCBS service was the only source checked (PCBS, GeoMOLG, OSM) that provides verified polygons for all selected localities — see Step 2 investigation summary in §1.6.

### 1.2 Selected localities

| LOCCODE | NAMEEN (as in source) | NAMEAR (as in source) | PCBS OBJECTID |
|---|---|---|---|
| 11150920 | Nablus | نابلس | 230 |
| 11150960 | Balata Camp | مخيم بلاطة | 98 |
| 11150930 | 'Askar Camp (al Qadeem) | مخيم عسكر) القديم( | 96 |
| 11150931 | 'Askar Camp (al Jadeed) | مخيم عسكر )الجديد( | 97 |
| 11150875 | Beit Wazan | بيت وزن | 94 |
| 11150835 | Zawata | زواتا | 93 |
| 11150880 | 'Ein Beit el Ma Camp | مخيم عين بيت الماء | 95 |

All 7 codes were verified to exist (exactly 1 feature each, polygon geometry with non-empty extent) **before** download.
Names are kept exactly as delivered (including the source's misplaced parentheses in the Arabic Askar names).

**Rafidia** is not a separate PCBS locality. The OSM place point "Rafidia Al-Balad" (node 432101379) falls inside the Nablus polygon (11150920). No separate Rafidia boundary was created.

### 1.3 Raw files (read-only) – `data/raw/pcbs/2026-12-13/`

| File | Content |
|---|---|
| `localities_selected_native_3857.esrijson` | The 7 features exactly as stored on the server (EPSG:3857). **Used as processing input.** |
| `localities_selected_wgs84.geojson` | Same 7 features, reprojected by the server to EPSG:4326 (kept for reference/interoperability). |
| `layer_metadata.json`, `item_metadata.json` | Service and item descriptions at access time. |
| `download_manifest.json` | Full request URLs, where-clause, access time, feature counts, SHA-256 checksums. |

### 1.4 Processing – `analysis/02_build_study_area.py`

1. Read the native EPSG:3857 Esri JSON (one fewer transformation than starting from the server's WGS84 copy).
2. Checks on the raw data: completeness of the 7 codes, duplicate `LOCCODE`, duplicate `OBJECTID`, identical geometries, geometry validity (GEOS `is_valid_reason`). The script is written to **stop without writing anything** if any polygon is invalid or duplicated — nothing is silently repaired or removed.
3. Reprojection 3857 → **EPSG:28191** using explicitly the EPSG operation *"Palestine 1923 to WGS 84 (1)"* (stated accuracy **≈ 2 m**, PROJ 9.8.1). The "ballpark" fallback (unknown accuracy) is refused by the script.
4. Validity re-checked after reprojection; structure (parts, holes, vertices) recorded.
5. Pairwise topology check: overlaps (intersection area > 0), shared edges, and "near gaps" (polygons < 5 m apart but not touching).
6. `study_area` = union (dissolve) of the 7 polygons; holes in the union are reported as enclosed gaps.
7. `study_area_buffer_3km` = planar buffer of `study_area` by 3 000 m in EPSG:28191 (16 segments per quarter circle). It **includes** the study area itself (it is the full extent used later to retain facilities within ~3 km outside the boundary).
8. Areas: planar area in EPSG:28191, cross-checked with ellipsoidal (geodesic, WGS84) area.
9. The source's `Shape__Area` / `Shape__Length` fields were **not carried over** to the processed layer: they are measured in Web Mercator and overstate true area by ≈ 40 % at this latitude.

Full QA report: `data/processed/qa/step3_geometry_qa.json`.

### 1.5 Processed layers – `data/processed/nablus_health.gpkg` (EPSG:28191)

| Layer | Features | Description |
|---|---|---|
| `localities` | 7 | PCBS fields + `area_km2`, `area_km2_geodesic_check`, `source`, `access_date` |
| `study_area` | 1 | Union of the 7 localities; `loccodes`, `n_localities`, `area_km2`, `method` |
| `study_area_buffer_3km` | 1 | Study area + 3 km; `buffer_m`, `area_km2`, `method` |

#### Geometry validation results (2026-12-13)

- 7 / 7 codes present; no unexpected codes; no duplicate codes, IDs or geometries.
- All 7 polygons **valid** in EPSG:3857 and after reprojection to EPSG:28191.
- All are single-part polygons. Nablus (11150920) has **4 interior holes** whose areas match the four camps exactly (Balata 273 702 m², Old Askar 135 536 m², New Askar 99 926 m², 'Ein Beit el Ma 57 261 m²): PCBS cuts the camps out of the city polygon.
- **No overlaps** between any pair. All six other localities share an edge with Nablus. No near-gaps (< 5 m) found.
- The union is a single valid polygon with **no holes** → the camps fill the Nablus holes exactly; no enclosed gaps.

#### Areas (EPSG:28191 planar; geodesic check agrees to ≤ 0.02 %)

| LOCCODE | Locality | Area (km²) |
|---|---|---|
| 11150920 | Nablus | 41.2113 |
| 11150835 | Zawata | 2.9877 |
| 11150875 | Beit Wazan | 1.3449 |
| 11150960 | Balata Camp | 0.2737 |
| 11150930 | Askar Camp (Old) | 0.1355 |
| 11150931 | Askar Camp (New) | 0.0999 |
| 11150880 | 'Ein Beit el Ma Camp | 0.0573 |
| | **Study area (union)** | **46.1104** |
| | Study area + 3 km buffer (total) | 206.8903 |
| | 3 km ring only (buffer − study area) | 160.7799 |

### 1.6 Sources investigated but not used (Step 2, 2026-12-13)

| Source | Finding |
|---|---|
| OpenStreetMap (Overpass, data timestamp 2026-12-13 10:05 UTC) | No administrative boundary relation for Nablus city or any selected locality. Localities exist only as **place points** (Nablus node 293546203, Zawata 333125118, Beit Wazan 333125569, Balata 334200011, Askar Old 8258942484, Askar New 8258942485, Rafidia Al-Balad 432101379). Way 1590511019 (`place=city`, "Nablus") is unsourced, created by one mapper in Dec 2026, includes Beit Wazan and Zawata and excludes the camps → not used. Nablus Governorate relation 4733523 is tagged `boundary=disputed`, admin_level 5. |
| GeoMOLG (geomolg.ps) | Web viewer is a JavaScript (Geocortex) application; no publicly reachable REST service directory found (`/arcgis/rest/services`, `/server/rest/services` → 404). Not accessible programmatically. |
| Central Elections Commission | "GIS Layer of Local Authorities 2023 – Shape File" exists (`elections.ps/Portals/0/Auths 2023 - ShapeFile.rar`, 5.1 MB, 2023-08-15). Local-authority (municipal) jurisdictions, not PCBS localities; no licence stated. **Not downloaded.** |

### 1.7 Known limitations

1. **Licence:** the PCBS item states no licence or terms of use. Used here for academic, non-commercial analysis with attribution to PCBS. Permission from PCBS should be requested before any redistribution.
2. **Vintage:** the service was published 2023-09-05; the census/reference year of the boundaries is not stated (probably the 2017 census locality frame — **unconfirmed**).
3. **Locality ≠ municipality:** PCBS locality polygons are statistical units. They can differ from municipal (local-authority) jurisdictions and from the built-up area. The Nablus locality (41.2 km²) extends well beyond the built-up city, notably to the north-east and south-east.
4. **Rafidia** has no own boundary; it is part of the Nablus locality and can only be represented as a place point.
5. **Transformation accuracy:** WGS84/Web-Mercator → Palestine 1923 datum shift is accurate to ≈ 2 m. This is negligible at the scale of this study, but positions are not survey-grade.
6. **Area measure:** EPSG:28191 (Cassini-Soldner) is not an equal-area projection; near Nablus the distortion is negligible (planar vs geodesic difference ≤ 0.02 %).
7. **Buffer:** the 3 km buffer is a straight-line (Euclidean) distance, not a travel distance, and it ignores barriers, checkpoints and terrain.

---

## 2. Healthcare facilities – OpenStreetMap (Phase 1, Step 4)

### 2.1 Sources and download

| Item | Health download | Settlement-context download | Wikidata |
|---|---|---|---|
| Source | OpenStreetMap via Overpass API | OpenStreetMap via Overpass API | Wikidata API (`wbgetentities`) |
| Server | https://overpass-api.de/api/interpreter | https://overpass-api.de/api/interpreter | https://www.wikidata.org/w/api.php |
| Request time (UTC) | 2026-12-13 (see manifest) | 2026-12-13 (see manifest) | 2026-12-13 |
| OSM snapshot (`timestamp_osm_base`) | **2026-12-13T10:40:48Z** | **2026-12-13T10:41:49Z** | – |
| Raw folder | `data/raw/osm/2026-12-13/health/` | `data/raw/osm/2026-12-13/settlement_context/` | `data/raw/wikidata/2026-12-13/` |
| Raw objects | 191 (187 nodes, 4 ways, 0 relations) | 135 (83 nodes, 50 ways, 2 relations) | 51 entities + P31 class labels |
| Licence | ODbL 1.0 – "© OpenStreetMap contributors" | ODbL 1.0 | CC0 1.0 |
| Script | `analysis/03_download_osm_health.py` | same | same |

Each raw folder holds the exact query (`query.overpassql`), the server response saved **byte-for-byte** (`response_raw.json`) and `download_manifest.json` (server, request time, snapshot timestamp, counts by type/tag, SHA-256). The processing script verifies the checksum before reading. Download area: bbox **S 32.143, W 35.161, N 32.294, E 35.361** (buffer extent + ~0.005°); the exact selection uses the `study_area_buffer_3km` polygon in EPSG:28191.

Overpass returned HTTP 502 / empty responses on the first attempts (all three servers); the script retried automatically and succeeded on overpass-api.de. Responses containing an Overpass `remark` (error/timeout) are rejected.

### 2.2 Tags used

- **Main healthcare:** `amenity=hospital|clinic|doctors|dentist|pharmacy` and any `healthcare=*` value documented on the OSM wiki.
  `type` = amenity value; otherwise healthcare value (`doctor` → `doctors`). A disagreement between both tags would set `tag_conflict=1` (none occurred).
- **Separate layers:** `emergency=ambulance_station` → `emergency_ambulance_stations`; `amenity=nursing_home|social_facility` (or `healthcare=nursing_home`) → `health_excluded`.
- **Context only:** `building=hospital|clinic` outlines → `context_health_buildings` (`counted_as_facility = 0`, never facilities).
- **Not included:** `shop=chemist`, `shop=medical_supply`, lifecycle prefixes (`disused:`, `was:`).

### 2.3 Processing – `analysis/04_process_osm_health.py`

1. Geometry: node → point; closed way → polygon; open way → line (flagged); multipolygon relation → polygon (none present). Reprojected 4326 → EPSG:28191 with *"Palestine 1923 to WGS 84 (1)"* (≈ 2 m).
2. Selection: an object is kept if its **original geometry intersects** `study_area_buffer_3km`. Geometries are **not clipped, not repaired**.
3. Analysis point: node itself; polygon → point-on-surface. `location_zone` / `in_study_area` = whether that point is in the study area or only in the 3 km ring.
4. Names: `name_raw` = original `name` unchanged; `name_ar` = `name:ar`, else `name` if Arabic-only; `name_en` = `name:en`, else `name` if Latin-only. No translation or transliteration.
5. Name comparison key (function `norm()`; used **only** for duplicate comparison – stored names `name_raw`, `name_ar`, `name_en` and the raw OSM data are never changed). Steps, in order:
   1. Unicode NFC composition (e.g. و + combining hamza U+0654 → ؤ), so text stored in decomposed form keeps its letter.
   2. Remove invisible bidi control marks (U+200E/F, U+202A–E, U+2066–9, U+061C, U+FEFF) and tatweel (U+0640).
   3. Remove Arabic diacritics = combining marks (Unicode category Mn) in U+0600–U+06FF, **except** U+0653–U+0655 (madda, hamza above, hamza below), which are kept.
   4. Alef variants أ إ آ ٱ → ا. **This is the only letter-to-letter mapping.**
   5. Latin letters lower-cased; punctuation → space; whitespace collapsed.

   The letters **ي ئ ى و ؤ ه ة are preserved and never converted into one another** (verified by test: each letter maps to itself; المخفية ≠ المخفيه, مستشفى ≠ مستشفي, مؤسسة ≠ موسسة, مئذنة ≠ ميذنة). Names from `name`, `name:ar` and `name:en` are all compared.
6. Deduplication rules (all decisions in `health_dedup_log` and `data/processed/qa/step4_dedup_log.csv`):
   - **R2 auto-merge** only if: same type **and** node inside / ≤ 10 m from polygon **and** names match or one missing **and** the pairing is one-to-one. Both OSM IDs kept in `merged_osm_ids`.
   - **R2 flagged:** same type but names differ, or several candidate points for one polygon (ambiguous).
   - **R3:** different type inside a facility polygon → kept separate, `within_fac_id` set (only if truly inside).
   - **R5 flagged (never merged):** same type ≤ 50 m with equal names (high), one/both unnamed (medium), similar distinctive names ≥ 0.8 after removing generic words such as صيدلية/pharmacy (medium, R5b); same type 50–200 m with equal names (low).
   - Different types are **never merged**. All flagged pairs are combined into one consistent `dup_group` per connected set.
   - `colocated_group`: different facilities in the same building/footprint or ≤ 5 m apart.
7. Review hints (`review_note`, type **not** changed): names suggesting ambulance, elderly home, administration, physiotherapy, health centre, Red Crescent.
   For `type = hospital` only: `hospital_verification` = `unverified` (name suggests another function, or unnamed) or `as_tagged`; the reason is in `hospital_verification_reason`. These records keep their original OSM type and are **not** removed; the field is for later hospital-specific analysis.
8. Settlement flag: see §2.5.
9. Step 3 layers are fingerprinted before and after writing; result: **unchanged**.

Note: a first processing run wrote inconsistent `dup_group` IDs (a facility in two flagged pairs kept only the second ID) and set `within_fac_id` for a point 9 m *outside* a polygon. The script was corrected and the seven Step-4 layers of that run were deleted and regenerated (raw data and Step 3 layers untouched).

### 2.4 Processed layers (EPSG:28191)

| Layer | Geometry | Features | Content |
|---|---|---|---|
| `health_facilities` | Point | **171** | Main analysis layer (required fields `fac_id, name_ar, name_en, type, operator, source, osm_date` + traceability/QA fields, `tags_json`) |
| `health_facility_footprints` | Polygon | 2 | Original outlines of facilities mapped as ways (`clipped = 0`) |
| `context_health_buildings` | Polygon | 3 | `building=hospital` outlines (context only) |
| `emergency_ambulance_stations` | Point | **0** | No `emergency=ambulance_station` object exists in the area |
| `health_excluded` | Point | 2 | 1 nursing home, 1 social facility (original tags + reason) |
| `context_settlements` | Polygon | 8 | Settlement polygons confirmed via Wikidata |
| `health_dedup_log` | table | 9 rows | Every merge/flag/keep-separate decision |

`osm_date` = the OSM object's last-modification date (`timestamp`). The download date (2026-12-13) is stored separately in `download_date` and in the manifests.

#### Results

| Type | Study area | 3 km ring | Total |
|---|---|---|---|
| pharmacy | 66 | 16 | 82 |
| doctors | 21 | 19 | 40 |
| clinic | 16 | 5 | 21 |
| hospital | 15 | 2 | 17 |
| dentist | 8 | 2 | 10 |
| centre (`healthcare=centre`) | 1 | 0 | 1 |
| **Total** | **127** | **44** | **171** |

- By OSM type: 169 nodes, 2 ways.
- 16 raw objects lie outside the buffer (listed in the QA report) – not in processed layers, still in raw.
- Missing: no name at all 1; `name_ar` 8; `name_en` 37; `operator` 170 (only 1 facility has an operator).
- Invalid geometries: none. Open ways: none. Tag conflicts: none.
- Last edit year of the 171 facilities: ≤ 2010: 47; 2011–2018: 50; 2019–2023: 57; 2024–2026: 17.
- Deduplication: **0 automatic merges**; **7 review groups with 15 facilities** (3 high, 1 medium, 2 low, 1 point/polygon review); 1 different-type case kept separate; 1 co-location group.
- 10 facilities carry a `review_note` (e.g. two ambulance centres, a Health Directorate office, a Red Crescent elderly home and a physiotherapy centre tagged `amenity=hospital`).
- Hospitals: **8 `as_tagged`, 9 `unverified`** (N4297074605 Health Directorate, N4317842391 Red Crescent centre, N4317864289 "Ambulance station", N431919386 "Health Center", N432101121 "Salem Emregency Point", N432172425 physiotherapy, N5405639426 Red Crescent elderly home, N8391971717 ambulance centre, W1591809501 unnamed polygon). All 7 duplicate groups remain flagged for manual review (`reviewed = pending`).

### 2.5 Settlement context

- Candidates: named `landuse=residential` / `place=*` polygons and `admin_level=8` boundaries from OSM.
- A polygon is **confirmed** only if (a) its own `wikidata` item has P31 = *Israeli settlement*, *Israeli outpost* or *Nahal settlement*, or (b) it contains a same-name place node whose `wikidata` item has such a P31. Items that are also *regional council of Israel* are rejected (jurisdictions, not settlement areas): relation 3118471 (Shomron Regional Council) was rejected.
- Confirmed in/intersecting the buffer (8): Har Bracha (way 78495348), Itamar (78500529), Sne Yaakov (222551891), Elon Moreh (547892068), Havat Gilad (552214890), Shaveh Shomron (554561173), Kdumim (way 554734412 and relation 11993360).
- **Unconfirmed** (no Wikidata link; **not** used): 10 polygons, e.g. Kiryat Luza (219048404), Lehava, Meged Shamayim, Mitzpe Yitzhar, Shalhevet, Yetedot Farm, Eival – listed in the QA report.
- Place points are not used as boundaries. `settlement_flag = 1` only when a facility's analysis point lies inside a confirmed polygon. **Result: 0 facilities flagged.**

### 2.6 Known limitations

1. **Completeness unknown:** no official facility list was available to compare; counts describe OSM, not reality. Doctors/dentists in multi-storey buildings are likely under-mapped.
2. **Currency:** 47 facilities were last edited in 2010 or earlier; `osm_date` is a last-edit date, not a verification date.
3. **Mis-tagging:** several `amenity=hospital` objects are not hospitals by name (ambulance centres, Health Directorate, elderly home, physiotherapy centre). Type was kept as tagged and flagged for review.
4. **No ambulance stations** are tagged as such; emergency services exist in OSM only as (mis-tagged) hospitals.
5. **Operator/ownership** is almost entirely missing (1 of 171).
6. **Inconsistent names** (e.g. `name` ≠ `name:ar` on node 4654162292; spelling variants ة/ه) – handled by flags, not by changing names.
7. **Settlements:** only Wikidata-confirmed polygons are used; unconfirmed outposts are not flagged. A facility inside an unconfirmed outpost would not get `settlement_flag`.
8. Positions are approximate (mapper placement + ≈ 2 m datum transformation).
9. **Query-file checksums:** the SHA-256 recorded for `query.overpassql` in both OSM manifests was computed on the query with LF line endings (exactly as sent to Overpass); the file on disk was written by Windows with CRLF endings, so a direct byte check does not match. Converting CRLF → LF reproduces the recorded hash exactly, and the files are unmodified since download (timestamps 12:42:32 / 12:43:05 local). The raw files and manifests were deliberately **not** edited; `03_download_osm_health.py` now writes the exact bytes for future downloads. All data responses (`response_raw.json`, PCBS, Wikidata) verify byte-for-byte.

### 2.7 Step 4 audit (2026-12-13)

- **Concern:** whether the name comparison converts ي↔ئ, و↔ؤ, ه↔ة, ى↔ي. **Finding:** the implemented function never did any of these (the earlier wording “No ي/ى, ة/ه, ؤ/و, ئ/ي substitutions” described their *absence*; §2.3 item 5 now lists the steps explicitly).
- **Latent issue found and fixed:** the diacritic range U+064B–U+065F included the *combining* hamza marks U+0654/U+0655. For text stored in decomposed form (e.g. و + U+0654), removing the mark would have turned ؤ into و (and ئ into ي). No name in the current raw data contains U+0653–U+0655 and all names are already NFC, so this had **no effect on the results**. The function now applies NFC first and keeps U+0653–U+0655.
- **Added:** `hospital_verification` / `hospital_verification_reason` fields.
- **Effect of the re-run:** all 171 facilities, all other layers, every attribute and geometry, the 9-row decision log, the 7 duplicate groups and their similarity scores are **identical** to the previous run; only the two new fields and the QA sections `hospital_verification` / `name_normalisation` were added. Step 3 layers were fingerprinted before/after: **unchanged**.

---

## 3. Road network – raw download (Phase 1, Step 5a)

Environment: project `.venv` (Python 3.12.13, OSMnx 2.2.0, PROJ 9.8.1) – see `docs/environment.md`.
Script: `analysis/05_download_osm_roads.py`; inventory: `analysis/05b_road_tag_inventory.py`.

### 3.1 Download

| Item | Roads | Context (barriers / checkpoints) |
|---|---|---|
| Server | https://overpass-api.de/api/interpreter | same |
| Request time (UTC) | 2026-12-13T11:24:42 | 2026-12-13T11:25:20 |
| OSM snapshot | **2026-12-13T11:24:21Z** | 2026-12-13T11:24:21Z |
| Query | `way["highway"]; (._; >;); out meta;` (XML) | `node["barrier"]; nwr["military"="checkpoint"]; nwr["barrier"="checkpoint"]; nwr["checkpoint"]; out meta geom;` (JSON) |
| Bbox S,W,N,E | 32.136, 35.153, 32.301, 35.370 | same |
| Raw objects | 6 355 ways, 100 570 nodes, 0 relations (20.7 MB) | 37 nodes |
| Raw files | `data/raw/osm/2026-12-13/roads/highways_raw.osm` – SHA-256 `3f111f02…cf5394` | `data/raw/osm/2026-12-13/road_context/response_raw.json` |
| Licence | ODbL 1.0, © OpenStreetMap contributors | same |

- Extent = bounding box of `study_area_buffer_3km` + 1 000 m (computed in EPSG:28191, converted with "Palestine 1923 to WGS 84 (1)"), padded 0.003°. **No `network_extent` layer was created yet**; the approved polygons were only read.
- Overpass returns complete ways, so node coordinates reach slightly beyond the bbox (32.101–32.335 N, 35.129–35.423 E). Nothing was clipped.
- No filtering, simplification, reprojection or merging was applied. Query files are now written byte-for-byte (checksums verify directly).
- **Download problems (first attempt, 11:20–11:23 UTC):** overpass-api.de answered HTTP 504/502 ("server at capacity, request queue full – retry with exponential backoff"); the mirrors overpass.private.coffee and overpass.kumi.systems answered `runtime error: open64 … osm3s_osm_base` (database unavailable). Nothing was saved. The script was changed to use only the main server with exponential backoff (30 s → 600 s) and to declare lighter resource limits (`timeout` 900 → 300 s, `maxsize` 1 GB → 256 MB; this does not change which data are returned – an over-limit query fails with an error instead of returning partial data). The second run succeeded at the first attempt; no remarks/errors in either saved response.

### 3.2 Tag inventory (raw data, before any filtering)

Full tables: `data/processed/qa/step5_tag_inventory.json` and `.csv` (counts and geodesic km, overall and by `highway`).

Key observations:
- `highway`: residential 3 560 ways / 972 km; track 804 / 485 km; service 656 / 98 km; footway 303 / 26 km; tertiary 252 / 192 km; unclassified 239 / 113 km; secondary 160 / 110 km; primary 71 / 67 km; construction 67 / 24 km; trunk 56 / 46 km; path 55 / 22 km; steps 53 / 3.0 km; road 20; links, living_street 5, pedestrian 4, services 5, proposed 1. No motorway.
- Pedestrian-access tags are rare: `foot` on 33 ways (yes 23, no 10); `access` on 16; `sidewalk` on 1 way (sidewalk=no); separately mapped sidewalks (`footway=sidewalk`) 1.
- **Trunk/primary (140 ways, 114 km; refs 60, 55, 555, 548, 552, 588, 57 and 43 without ref): none has any pedestrian information** (no `foot`, no `sidewalk`).
- `surface` missing on 3 382 ways (55 % of km); `maxspeed=20` on 331 ways (mostly residential).
- Unusual: 68 lifecycle ways (construction/proposed), 20 `highway=road`, 5 `area=yes` (services), 12 closed pedestrian/service loops without `area`, 53 grade-separated ways, keys `cutting` (745 ways), `railway` (19), `informal` (12). No duplicate ways, no missing node references, no non-standard highway values.
- Way last-edit years: 2 030 ways edited in 2026, 1 000 in 2022; 91 last edited ≤ 2012.
- Context: 37 nodes – barrier=gate 25, entrance 4, yes 1, border_control 1, block 1; **5 `military=checkpoint` nodes** (incl. Huwwara, Shavei Shomron and Deir Sharaf checkpoints); 32 of the 37 lie on the road network. OSM information on access restrictions is likely incomplete and may be outdated.

### 3.3 Walking networks (Step 5b, built 2026-12-13)

Script: `analysis/06_build_walk_networks.py` (build `20261213T163852`), from the raw snapshot above and the frozen pedestrian rules draft-3.1. Full method, statistics, validation and limitations: `docs/walk_network_methodology.md`.

| Output | Content |
|---|---|
| `data/processed/networks/walk_strict_28191.graphml` | Strict simplified MultiDiGraph (7,776 nodes, 19,342 directed edges; 1,232.98 km physical) |
| `data/processed/networks/walk_inclusive_28191.graphml` | Inclusive simplified MultiDiGraph (8,988 nodes, 22,900 directed edges; 1,592.63 km physical) |
| `data/processed/networks/walk_network_audit.gpkg` | `walk_segments` (77,655 clipped segments, `in_strict` flag), `walk_segment_nodes` (75,193), `walk_boundary_nodes` (186), `walk_excluded_ways` (102), `geometric_crossings_review` (16) – lossless source of the unsimplified graphs |
| `nablus_health.gpkg` new layers | `network_extent`, `walk_strict_edges` (9,671), `walk_strict_nodes`, `walk_inclusive_edges` (11,450), `walk_inclusive_nodes`, `walk_components` (141 rows), `road_barriers` (32), `road_checkpoints` (5; context only) |
| `data/processed/qa/step5_network_validation.csv`, `step5_network_qa.json`, `step5_build_manifest.json` | 40 validation checks, statistics, checksums/fingerprints/environment |

Existing Step 3/4 layers and raw files were fingerprinted before and after the build: unchanged.

---

## 5. Phase 2 – Step 2A data acquisition (2026-12-13)

Script `analysis/07_phase2a_acquire_data.py`. Each folder has `download_manifest.json` (URL, HTTP Last-Modified/ETag, retrieval time, bytes, SHA-256, licence). 18/18 files re-verified. Report: `data/processed/qa/step2a_acquisition_report.json`. Acquisition extent = network extent + 300 m (WGS84 35.1525–35.3698 E, 32.1365–32.3010 N), entirely inside the 1°×1° tile N32E035.

| Folder (`data/raw/…/2026-12-13/`) | Dataset / version | Reference | Resolution | Licence | Usable? |
|---|---|---|---|---|---|
| `dem/fabdem_v1-2` | FABDEM V1-2 tile N32E035 (Hawker et al. 2022; DOI 10.5523/bris.s5hqmjcdj8yo2ibzi9b4ew3sn) | Copernicus DEM 2021_1 base | 1″ grid (≈ 26 m E–W × 31 m N–S here), EPSG:4326, EGM2008 heights, Float32 | CC BY-NC-SA 4.0 | Yes – no NoData in extent; 2.8–937.3 m |
| `dem/copernicus_glo30` | Copernicus DEM GLO-30 Public, COG N32 E035 (AWS) | 2011–2015 acquisitions (TanDEM-X) | as above; **surface** model | Copernicus DEM licence | Yes – sensitivity only |
| `population/pcbs` | PCBS Projected Mid-Year Population, Nablus Governorate by Locality 2017–2021 (`Nablus.xlsx`, page `NablusE.html`) | 2017–2021 projections (census 2017 base) | locality; codes are 6-digit (150920 = LOCCODE 11150920) | none stated | Yes – all 7 study localities present (2017: 188,632; 2021: 203,652) |
| `population/worldpop_r2025a` | WorldPop Global2 R2025A v1, PSE constrained 100 m, 2017/2020/2025/2026 | annual | 3″ (≈ 100 m) | CC BY 4.0 | Yes – alpha release, may change |
| `population/ghs_pop_r2023a` | GHS-POP R2023A 4326 3ss tile R6_C22, epochs 2020, 2025 | 5-year epochs | 3″ | CC BY 4.0 | Yes |
| `population/meta_hrsl` | Meta/CIESIN HRSL general v1.5.3 COG lat_30_lon_30 | not stated | 1″ | CC BY 4.0 | **No – 0 valid cells in the extent (no HRSL coverage of the study area)** |
| `osm/2026-12-13/health_full_extent` | Overpass, query identical to Step 4 health query, bbox widened to the full extent | snapshot 2026-12-13T15:42:20Z | — | ODbL | Yes – reconciled (below) |

**Acquisition notes.** FABDEM is distributed only as 10°×10° zips (this one 1.62 GB); with 14 GB free disk, only member `N32E035_FABDEM_V1-2.tif` was read with HTTP byte ranges, CRC-32-verified against the archive's central directory (byte-identical to the archive member; listing saved). PCBS serves an incomplete TLS chain: downloaded with Windows `curl` (certificate verified by the Windows trust store; verification never disabled). Files requested with `Accept-Encoding: identity` (exact server bytes).

**Not acquired / missing.** PCBS "Projected Mid-Year Population for Nablus Governorate by Locality 2017-2026" is listed in PCBS yearbooks but could not be located on the redesigned PCBS website. HRSL has no data for the area. No Palestinian MoH facility list was searched (OSM only).

**Facility reconciliation (Step 4 snapshot 10:40:48Z vs Step 2A 15:42:20Z).** All 187 healthcare objects present in both snapshots have the same OSM version (no edits in between); none deleted. The 171 Step 4 facilities (127 study area + 44 ring) are all unchanged. The 1 km margin has **11 candidates** (6 pharmacy, 2 doctors, 1 dentist, 1 clinic, 1 healthcare=laboratory): 8 were already in the Step 4 raw response but outside the 3 km buffer, 3 are new coverage from the wider bbox. They are raw, unprocessed inspection points in `data/processed/phase2/phase2a_inspection.gpkg` – not added to `health_facilities`. Items to review in Step 2B: a Red Crescent ambulance centre tagged `amenity=clinic`, and node 6771841957 (Hebrew name, `healthcare=laboratory`) which needs the Step 4 settlement check.

---

## 4. Outputs

| File | Description |
|---|---|
| `qgis/nablus_health_access.qgz` | QGIS project (project CRS EPSG:28191); groups "Healthcare (Step 4)", "Context (Step 4)", "QA tables (Step 4)", "Road network (Step 5)", "Study area (Step 3)", "Basemap" |
| `outputs/maps/step3_study_area.png` | Map: localities, study area, 3 km buffer (200 dpi, A4 landscape) |
| `outputs/maps/step4_healthcare_facilities.png` | Map: OSM healthcare facilities by type, flagged review cases, settlements (context), study area and buffer, city-centre inset |
| `data/processed/qa/step4_health_qa.json`, `step4_dedup_log.csv` | Step 4 QA report and decision log |
| `qgis/nablus_health_access.qgz` group "Phase 2 data (Step 2A – preliminary inspection)" | DEMs, population grids, margin candidates (display only; GDAL PAM disabled so no sidecar files are written to raw folders) |
| `outputs/maps/step5_walking_networks.png` | Map (layout `Step5_Walking_Networks`): A. Inclusive by access status/caution; B. Strict by component type |

Basemap in the QGIS project: OpenStreetMap standard tiles, © OpenStreetMap contributors — **display/context only**, not analysed.

## 6. Phase 2 – Steps 2B–2D (2026-12-14)
Selected inputs: PCBS 2020 locality projections (official totals) × GHS-POP R2023A 2020 distribution (primary); WorldPop R2025A 2020 (alternative). HRSL excluded (no data). FABDEM/GLO-30 audited only. Full method, thresholds and limitations: `docs/accessibility_methodology.md`. Outputs: `data/processed/phase2/nablus_accessibility.gpkg`; QA `data/processed/qa/step2bcd_*`; map `outputs/maps/phase2_baseline_accessibility.png`; QGIS groups "Phase 2 — …" and layout `Phase2_Baseline_Accessibility`.

## 7. Phase 2 – Steps 2E–2I (2026-12-14)
No new downloads. Walking-speed values: Bohannon & Andrews (2011) table as reproduced by the University of Toronto iWalk guide (consistent with the original abstract); terrain: Tobler (1993) normalised. Method `docs/walking_time_methodology.md`; findings `docs/phase2_research_findings.md`; outputs `data/processed/phase2/nablus_walking_time.gpkg`, QA `data/processed/qa/step2efgh_*`, `step2g_time_summary.csv`, `step2h_scenario_summary.csv`; maps `outputs/maps/phase2_map1…8_*.png`; charts `outputs/charts/`.

## 8. Phase 4.1 – PCBS import, locality crosswalk and MCP-server tables (2026-12-14)

- **PCBS import** – `analysis/11_import_pcbs.py` reads the raw, hash-verified `data/raw/population/pcbs/2026-12-13/Nablus.xlsx` with the standard library only, and cross-checks every row against `NablusE.html`: 62/62 rows found, 0 mismatches after rounding. The import also checks that the 62 localities plus PCBS "Other Localities" equal the governorate total for every year (difference 0). Outputs:
  - `data/processed/pcbs/pcbs_nablus_locality_population_2017_2021.csv` – unrounded and published values for 2017–2021, value type *projection*, source URL and SHA-256.
  - `data/processed/pcbs/locality_crosswalk.csv` – the 7 study localities. Rule: GPKG `LOCCODE` = `"11"` + PCBS 6-digit code; all 7 matched; names in AR/EN from both sources; camp flag.
  - `data/processed/pcbs/pcbs_import_report.json`
- **Indicators** – `analysis/12_phase4_indicators.py` writes `data/processed/phase4/`:
  - `a1_facility_inventory*.csv` – category × locality × operator. 168/169 operators are UNKNOWN; operational status is unknown for all.
  - `a5_facilities_per_10k.csv` – PCBS 2020 denominator, ranked.
  - `a4_coverage_gaps.csv` – underserved population. It contains no residential-land dunams, because no residential/planning polygons were acquired.
- **Not available in the acquired data, and not fabricated:** PCBS 2022–2026 locality values; age structure; neighbourhood populations (PCBS publishes localities only); facility operators; operating status; emergency departments; dialysis centres; land use; planned residential zones.

## Phase 4.2 – Ministry of Health documents (RAG corpus)

> **Retired 2026-12-15.** Document search was removed from the website. The PDFs and their manifest were moved unchanged (SHA-256 verified) to `archive/moh_document_search_2026-12-15/data_raw_documents/2026-12-14/`. The app no longer uses them.

Downloaded 2026-12-14 by `analysis/13_acquire_documents.py` into `data/raw/documents/2026-12-14/` (read-only). `download_manifest.json` records each file's URL, SHA-256 hash, Last-Modified date and retrieval time.

| doc_id | Document | Language | Pages | Source |
|---|---|---|---|---|
| `moh_annual_2021` | Palestinian MoH Annual Health Report 2021 (التقرير الصحي السنوي – فلسطين 2021) | Arabic | 98 | moh.gov.ps (wp-content/uploads/2022/05); Last-Modified 2023-04-03 |
| `moh_strategy_2021_2025` | National Health Strategy 2021–2025 | English | 84 | https://www.moh.gov.ps/mohStatL/E_Strategic_Plan_2021-2025.pdf; Last-Modified 2021-03-02 |

**Limitations:**
- Neither document mentions Nablus by name in its text layer.
- The Arabic PDF's text layer has extraction artifacts: reversed lam-alef and repeated letters.
- Five pages (20, 21, 24, 25, 26) have garbled glyph mapping and are excluded from the index.
- Tables are read as running text.
- No walking-distance or travel-time access norm was identified in these documents. None is used as a threshold in the project; the 500 m–1 km and 15–30 min values are analysis scenarios, not official standards.

## 9. Natural-language locations – OSM named places (2026-12-15)

| Item | Value |
|---|---|
| Source | OpenStreetMap via Overpass API (`https://overpass-api.de/api/interpreter`), ODbL 1.0 © OpenStreetMap contributors |
| Downloaded | 2026-12-15 19:17 UTC (OSM snapshot 2026-12-15T19:17:11Z) |
| Area | bbox 32.136, 35.153 – 32.301, 35.370 (same as the 2026-12-13 roads download) |
| Query | named `place`, `amenity`, `junction`, `tourism`, `historic`, `leisure`, `shop`, `office`, `building`, `landuse` objects; `out tags center bb` |
| Raw files (read-only) | `data/raw/osm/2026-12-15/places/query.overpassql`, `response_raw.json` (1,428 nodes, 177 ways, 1 relation), `download_manifest.json` (sha256) |
| Script | `analysis/13a_download_osm_places.py` (refuses to overwrite an existing download) |
| Processed | `data/processed/places/place_index.gpkg` (layers `places`, `street_lines`; EPSG:28191) built by `analysis/13b_build_place_index.py`; `place_index_manifest.json` |
| Hand-made table | `data/processed/places/place_aliases.csv`: 36 common names → existing facility / OSM ids (no coordinates) |

**Assumptions:**
- A way's point is its centre as returned by Overpass, or the bbox centre when only bounds were returned.
- A street's point is the midpoint of its longest merged part of the walking network.
- A locality's point is a representative point inside the PCBS polygon.

**Limitations:**
- Names are as mapped in OSM on 2026-12-15. Some local names are not mapped (e.g. «دوار الشهداء»).
- Objects tagged only with a Hebrew name keep that name.
- Point features of extended objects are marked *approximate* when their extent is more than 150 m.

## 10. Nablus document collection for document search (RAG) – 2026-12-17

Downloaded 2026-12-17 by `analysis/14a_download_nablus_documents.py` into `data/raw/documents/2026-12-17/` (read-only).
`download_manifest.json` records each file's URL, SHA-256, retrieval time and known problems. The files are **not in git**
(48 MB, and the publishers hold the copyright): run the script to get them. It checks each file against the manifest.

| doc_id | Document | Publisher, year | Used for |
|---|---|---|---|
| `nablus_municipality_plan_2023_2026` | Local development plan of Nablus city (AR) | Nablus Municipality, 2023–2026 | Planned health facilities, health priorities |
| `nablus_urban_area_jssip_annex_2022` | Joint spatial and investment plan, Nablus urban area, Annex 1 (AR) | Ministry of Local Government, 2022 | Health-sector diagnosis (pp. 140–146) |
| `najah_accessibility_thesis_2007` | Accessibility measures to public services: Nablus city (AR) | An-Najah National University, 2007 | Why access is hard, which areas |
| `najah_rafidia_walkability_thesis` | Walkability, Rafidia Street (EN) | An-Najah National University, 2024 | Walking conditions |
| `nablus_sidewalks_gis_study` | Sidewalk conditions in Nablus, GIS (EN) | An-Najah National University, 2025 (upload date) | Sidewalk availability |
| `camps_phc_access_study_2026` | Access to primary care, Askar / Balata / Camp No. 1 (EN, CC BY-NC) | BMJ Global Health, 2026 | Barriers other than distance |
| `arij_zawata_profile`, `arij_beit_wazan_profile` | Village profiles (EN) | ARIJ, 2014 (2013 data) | Health services in 2013 |
| `who_west_bank_access_2022` | West Bank Access 2022 (EN) | WHO, 2022 | **Only** the "Nablus Closure" section |
| `unrwa_balata_camp`, `unrwa_askar_camp` | Camp pages (EN) | UNRWA, 2025 data | Number of health centres |

**Selection rule:** about Nablus, about health access or walking, published by a known institution, text readable, and answers a
question the map cannot answer alone.

**Rejected after reading:** MoH primary care report 2022 (Gaza only); Al-Balqa 2022 GIS paper (Tubas, not Nablus); EMHJ 2012 West Bank
GIS study (names Nablus once); building regulation No. 1 of 2016 (only land outside master plans, no mention of Nablus); the two MoH
documents used on 2026-12-14 (no mention of Nablus in their text layer).

**Limitations:**
- The plans describe **proposed** projects. They do not show that anything was built.
- Sources have different dates (2007–2026). Every answer must state the year.
- Digits are scrambled in parts of the JSSIP annex text layer (p. 140 prints 632 hospital beds; the text layer reads 621).
  Numbers from it must be checked on the page image.
- The camp study is qualitative: 20 female caregivers. It is not a statistical sample.
- The 2007 thesis does not measure walking only, so its difficulty ratings are not directly comparable with the map's walking times.
- No statutory land-use master plan of Nablus was found online.

**Test questions:** `tests/rag_questions.json` (15 draft questions: 6 documents only, 6 map + documents, 3 that must be refused).
The evidence text was checked on each cited page, and the fixed map values were checked against the MCP server on 2026-12-17.

### Document search: method and test results (2026-12-17)

`analysis/14b_build_document_index.py` cuts the relevant pages into 653 passages of about 900 characters; `mcp_server/rag.py` searches
them by keywords (BM25 plus an Arabic–English glossary). No AI model is used. The index holds third-party text, so it is **not in git**:
run `14a`, then `14b`. Test with `tests/eval_rag.py` and `tests/test_rag.py`.

| Question set | Right page in first 5 | Unanswerable questions refused |
|---|---|---|
| 15 approved questions (used to tune the search) | 13/13 (10/13 counting only the pages first listed) | 2/2 |
| 15 rewordings, first run, unseen | 8/12 | 1/3 |
| 16 new rewordings, first run, unseen, after fixes | 9/12 | 1/4 |

The unseen first runs are the realistic figures. After vocabulary fixes the last two sets score 12/12 and 11/12, but they are then no longer unseen.

**Limitation:** the search finds passages on the topic. It cannot reliably tell that the specific fact (a phone number, a price) is missing
from them. The answering step must check this before it answers.

### Document answers on the website (2026-12-17)

`app/documents.py` decides when a question needs the documents, the map, or both. Map numbers are written by code. The local model only
summarises the passages. Its summary is hidden when it has no source number, a number that is not in its sources, or a clearly wrong source.

**Translations:** the small model misread English (it turned "heavily impacted" into "closed"), so 12 key English passages were translated
into Arabic with an AI tool: `docs/document_translations_ar.json`. They are **not official and need review by the team**. The website shows the
original under each one. `14b` stops if an original is not on its page or a translation adds a number.

**Result** (`tests/results/rag_answers_2026-12-17.md`; judged with an AI tool against the sources, with fixes made along the way, so not an independent score):
36 answerable questions: 32 good, 3 flawed, 1 missed. Unanswerable questions: 10 of 10 handled without inventing an answer.

**Limitations:** wording errors can pass the automatic check, so the quoted source is the reference. A summary took about 10 to 100 seconds
on the test laptop. Page hits measured above do not prove that the written answer is right.
