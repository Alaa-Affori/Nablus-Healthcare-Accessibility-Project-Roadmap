# Phase 4.2–4.3 – Document retrieval (RAG) and Arabic chat-and-map application

Date: 2026-12-14. This builds on the validated Phase 2 GIS analysis and the Phase 4.1 MCP server; neither was changed.


> **Scope change (2026-12-15).** The website now covers only walking routes and walking access to **hospitals, primary care clinics and pharmacies**.
>
> **Removed:**
> - The Ministry of Health document search (RAG): the `search_documents` MCP tool, citation rendering and document examples.
> - The `data/processed/rag_index/` index.
> - The PyMuPDF dependency.
> - The BGE-M3 embedding model (deleted from Ollama).
>
> **Archived** in `archive/moh_document_search_2026-12-15/` (outside the app's data paths; ignored by git):
> - The two PDFs and their download manifest, byte-identical (SHA-256 checked).
> - `13_acquire_documents.py`, `14_build_rag_index.py`, `rag.py`, `documents.py` and `test_rag.py`.
>
> Sections 1–5 below describe the RAG design as it was built and tested on 2026-12-14. They are kept as a historical record and do not describe the current app.

## 1. Local AI runtime (Ollama)

| Setting | Value | Why |
|---|---|---|
| Host | Same computer as the project (Ollama 0.40.22 listens on 127.0.0.1:11434) | Verified by process path and listening socket |
| `OLLAMA_MODELS` | `C:\Users\hp\.ollama\models` (Windows **user** environment variable; Ollama's default folder) | Moved from `D:\ollama\models` on 2026-12-15 after C: was freed (36 GB free); C: is the fast NVMe SSD, so the model loads in about 34 s instead of about 75 s from the D: hard drive |
| `OLLAMA_MAX_LOADED_MODELS` | 1 | 8 GB RAM: the chat model and the embedding model are never resident together |
| `OLLAMA_NUM_PARALLEL` | 1 | One request at a time; less KV-cache memory |
| `OLLAMA_HOST` | not set → default `127.0.0.1:11434` | **Local only**; the unauthenticated API is not exposed |
| GPU | none used | Ollama drops the integrated Radeon GPU, so all inference runs on the CPU |

The server's own startup log line (`server config`) confirms all of these values.

**Endpoint configuration.** The application reads the endpoint from the environment variable `NABLUS_OLLAMA_URL` (default `http://127.0.0.1:11434`). If Ollama is ever moved to another computer:
- Never set `OLLAMA_HOST=0.0.0.0` on an open network.
- Connect through a private, authenticated channel instead: an SSH tunnel (`ssh -N -L 11434:127.0.0.1:11434 user@ollama-host`) or a private VPN such as WireGuard or Tailscale.
- Then point `NABLUS_OLLAMA_URL` at the tunnel end.

**Models** (pulled 2026-12-14; stored in `C:\Users\hp\.ollama\models` since 2026-12-15, 5.8 GB):

| Model | ID | Parameters | Quantization | Disk | Context | Capabilities |
|---|---|---|---|---|---|---|
| `qwen3:4b` | 359d7dd4bcda | 4.0 B | Q4_K_M | 2.5 GB | 262,144 (we use 4,096) | completion, tools, thinking. **Not used by the app** (see note) |
| `qwen3:4b-instruct-2507-q4_K_M` | 0edcdef34593 | 4.0 B | Q4_K_M | 2.5 GB | 262,144 (we use 4,096) | completion, tools. **App default** |
| `bge-m3` | 790764642607 | 567 M | F16 | 1.2 GB | 8,192 | embedding (1,024 dimensions) |

**Why a second 4B model (justified fallback).** The `qwen3:4b` tag currently points to the *thinking-only* 2507 release. With `think=false` it still writes its reasoning into the answer text, and `/no_think` is ignored. One routine tool-selection turn produced more than 1,300 tokens at about 3 tok/s, which on this CPU-only laptop meant several minutes per question. The *instruct* 2507 build has the same size and quantization, has no thinking phase, and returns a tool call in about 40 tokens. `qwen3:8b` and `qwen3:1.7b` were **not** downloaded.

**Measured resources** (HP ProBook 455 G7, Ryzen 7 4700U, 8 GB RAM, CPU-only):

| Item | Measurement |
|---|---|
| llama-server, instruct 4B at `num_ctx` 4096 | working set about 3.1 GB, private 3.17 GB; KV cache 576 MB |
| Speed | prompt eval about 39 tok/s; generation 4.8 tok/s (about 3 tok/s when RAM is tight) |
| Cold load | about 34 s from the C: SSD (about 75 s earlier from the D: HDD); first question only, `keep_alive` is 30 min |
| MCP server | working set 90–250 MB (peak 378 MB); a warm tool call takes 0.2–1.5 s |
| Streamlit | working set about 170 MB, private about 420 MB |
| Free RAM with everything running | about 0.4–0.95 GB |
| RAG index build, BGE-M3 (585 chunks) | 648 s; the chat model is unloaded first |
| Index size on disk | 3.6 MB |

## 2. RAG (Phase 4.2)

**Documents.** Both are official Ministry of Health (Palestine) publications, saved unmodified in `data/raw/documents/2026-12-14/`. Their URLs, SHA-256 hashes, HTTP Last-Modified headers and retrieval times are in `download_manifest.json`.

1. التقرير الصحي السنوي – فلسطين 2021 (Palestine Health Annual Report 2021): Arabic, 98 pages.
2. National Health Strategy 2021–2025: English, 84 pages.

**Extraction.** PyMuPDF reads text page by page, so every chunk keeps its exact PDF page and the printed page label.

Quality checks, recorded in `data/processed/rag_index/extraction_report.csv` and `index_manifest.json`:

| Check | Result |
|---|---|
| Scanned pages / no text layer | Only covers and blank pages. The Arabic report has 188 embedded images (charts and tables); text inside images is **not indexed** |
| Arabic presentation-form characters | None |
| Reversed lam-alef ligature ("خالل" for "خلال", "األ" for "الأ") | Frequent |
| Justification stretching (repeated letters: "مستتتشتتفيات", "بلككككغ") | Frequent |
| **Unreadable glyph mapping** | On a few pages the text layer is garbled (dictionary ratio of very common Arabic words < 0.02, against 0.04–0.10 on readable pages). These pages are **excluded from the index** and listed in the manifest |
| Nablus-specific text | The 2021 national report contains **no extractable "نابلس" text**. Governorate breakdowns appear only in images. The index therefore cannot answer Nablus-specific facility statistics; it answers national statements |

**Index.** Stored in `data/processed/rag_index/`:
- `chunks.jsonl`: verbatim text, page, printed page and flags.
- `embeddings.npy`: BGE-M3 via Ollama `/api/embed`, L2-normalised.
- `index_manifest.json`

Chunks are about 900 characters with 150 characters of overlap and never cross a page boundary. The chat model is unloaded before indexing.

**Retrieval** is hybrid:
- semantic cosine similarity;
- BM25 over an artifact-tolerant normalisation: alef forms removed, repeated letters collapsed, diacritics and tatweel removed;
- the two rankings fused with Reciprocal Rank Fusion (k = 60).

**Evidence gate.**
- If the best cosine score is below **0.52**, the tool returns `no_results` (no passages).
- Otherwise it returns passages scoring at least **0.42** (the passage floor), ordered by hybrid RRF.
- How the values were set: off-topic test questions scored 0.375–0.482, and answerable questions scored 0.557–0.707.
- A floor lower than the gate keeps cross-lingual passages: Arabic questions about the English strategy score lower than same-language matches. Citations quote the PDF text layer verbatim, including the artifacts above. The query embedding is requested with `keep_alive=0`, so BGE-M3 unloads immediately.

**MCP tool.** `search_documents` is the 8th tool. It returns passages with document title, publisher, reference year, exact `page_reference` (PDF page and printed page), source URL, and semantic, BM25 and fused scores.

## 3. Arabic application (Phase 4.3)

`app/streamlit_app.py` uses Streamlit and streamlit-folium, with an Arabic RTL layout.

**Pipeline:**
1. Arabic question.
2. `app/agent.py` sends **Qwen3 4B** through Ollama `/api/chat`, with `think=false`, `num_ctx` 4096, temperature 0.1 and 8 compact tool schemas.
3. The model's tool call goes to the **official MCP Python client**, which keeps a persistent stdio session to the project MCP server.
4. The MCP server returns the GIS, PCBS or RAG result.
5. A **compact** result goes back to the model: no GeoJSON, top items only.
6. The model writes the Arabic answer.
7. The **full GeoJSON** goes straight to the Leaflet map.

**Compact versus validation schemas.** The model sees about 1.5 K tokens of compact schemas. The agent translates compact arguments into the complete MCP arguments: map selections, network version and speed. The MCP server still validates everything against its full typed schemas.

**State kept across turns:**
- the selected point or polygon;
- network version and speed;
- the previous tool call (for follow-ups such as "change the distance to 800 m");
- the last 2 question/answer pairs.

**Deterministic safeguards around the LLM** (none of them computes GIS values):
- **Tool-use guard.** If the model answers a factual question without calling a tool, it is reminded once. If it still calls none, a labelled keyword *rule router* calls the tool (`selected_by = rule_router`). Answers that use no tool show a "not verified by data" warning.
- **Locality grounding.** A locality the user never wrote is rejected (for PCBS and place queries) or dropped, so the scope stays the whole study area. Example of what this prevents: substituting "Zawata" for "Rafidia".
- **Year grounding.** A single year written by the user overrides the model's year argument. As a result, "2026" reaches the PCBS tool, which returns `year_not_available`, instead of 2020 data being reported as 2026.
- **Citation verification.** Every page number in the answer must belong to a passage that `search_documents` actually returned; any other page reference is removed. The verified source list (title, PDF/printed page, URL) is appended by code, not by the model.

**No GIS computation in the app.** Every number comes from an MCP tool. The only local data are:
- display layers (localities and facility markers);
- a gazetteer of the 7 locality representative points, used to turn a place name into a query point.

**Deterministic fallback.** If Ollama is unavailable, a rule-based keyword router calls the same MCP tools and prints the compact result. It is labelled "وضع احتياطي – ليس نموذج لغة" (*fallback – not a language model*) and is never presented as an LLM.

## 4. Integrity rules carried into the application

- **Reference dates.** Population = PCBS 2020 projections; roads and facilities = OSM 2026-12-13. Both are shown on every tool result and in the sidebar.
- **Modelled walking access** is not actual access. There is no driving model; driving questions are answered with walking results and say so.
- **Operating status** is unknown.
- **Coverage gaps** are population, not residential land (no residential polygons).
- **Unavailable values are refused.** For example, PCBS years outside 2017–2021, age structure, and neighbourhood populations return explicit statuses and are never generated.
- **Documents.** Only returned passages may be cited. Below the evidence threshold the tool returns `no_results`.

## 5. Test results (2026-12-14)

| Test | Result |
|---|---|
| MCP server: direct tool calls through the official MCP client (`tests/test_mcp_server.py`) | **37/37** pass; 8 tools registered |
| RAG retrieval (`tests/test_rag.py`) | **10/11**: 7/8 answerable questions hit the ground-truth page in the top 5; 3/3 off-topic questions return `no_results` |
| Arabic end-to-end, LLM-driven (`tests/e2e_arabic.py`, 26 questions, final run 3) | correct tool chosen by the LLM **25/26**; correct arguments 24/26; numerically correct **24/26**; honest answer text **26/26**; all four **23/26**. Latency: median 76 s, min 22 s, max 213 s |
| PCBS cases re-run after the year-grounding fix | E11 (2026) now returns `year_not_available` and the answer gives no figure |
| System tests | S1: Ollama unreachable → labelled rule-based fallback answers ✔. S2: MCP unavailable → `mcp_unavailable` status, no invented numbers ✔ |
| Phase 1/2 regression checks | 22/22, 30/30, 50/50 pass; no GIS output or QGIS project file modified in Phases 4.2–4.3 |

**Run history (the same 26 questions):**

| Run | Change | All four checks |
|---|---|---|
| 1 | baseline | 16/26 |
| 2 | tool-use guard | 15/26 |
| 3 | grounding, citation verification, clearer tool descriptions | 23/26 |

Results files are in `tests/results/` (`e2e_arabic_results.json/.md` and the `_run1`/`_run2` archives).

**Remaining known weaknesses:**
- E15: the LLM did not call a tool for a Jenin coordinate. The rule router supplied it, so the result was `outside_coverage`, but this is not counted as an LLM selection.
- E17: "Rafidia" (not a PCBS locality) is now rejected rather than substituted. The answer is honest, but the scorer expected the tool to receive `unknown_locality`.
- The model sometimes paraphrases figures loosely. Example: in one app run it described 100 % *gap* localities as "100 % coverage". Tables and the map always show the exact MCP values, so treat the tables as authoritative.
- No passage in the two MoH documents refers to Nablus specifically. The 2021 annual report has 5 pages with garbled glyph mapping; these are excluded from the index.

## 6. Application fixes (2026-12-15)

**Deterministic fast path.** `app/intents.py` recognises common Arabic questions whose inputs are complete:
- counting facilities within a distance;
- nearest facility;
- service area;
- coverage gaps;
- rankings;
- Strict-versus-Inclusive comparison;
- follow-ups such as «غيّرها لـ800 متر» (*change it to 800 m*).

For these, it calls the MCP tool directly, and `app/presenters.py` writes the Arabic answer from the tool result only. In the UI the result is labelled «مسار محدد … بدون نموذج لغة» (*fixed path … without a language model*). Other questions still go to Qwen3. The fast path can be switched off in the sidebar. The end-to-end LLM test (`tests/e2e_arabic.py`) runs with it disabled, so it still measures LLM tool selection.

**Follow-up state.**
- `MapState.last_radius_search` stores the complete MCP arguments of the last *successful* point-and-radius search. A failed or unrelated call never overwrites it.
- A radius follow-up changes only `radius_m`, plus the distance method if the user explicitly asks for another one.
- Missing inputs produce an Arabic clarification and no tool call. Examples: no point selected, no facility type, invalid coordinates, or no earlier search to change.

**Settings.**
- The sidebar network (Strict or Inclusive) and walking speed are sent to every applicable tool, including `summarize_by`.
- `summarize_by` now also echoes the speed it used in its `query`.
- Every result shows the method, network and speed the tool actually evaluated.
- The two coverage cards are computed for the current settings and labelled with them. The population and facility-count cards are marked as not affected by the settings.

**Map.**
- One labelled, toggleable layer per tool result. A Strict-versus-Inclusive comparison therefore shows two layers.
- A turn without map output clears the earlier analysis layers but keeps the base layers and the user's point or polygon.
- The route legend says whether the drawn route is the *fastest terrain-adjusted* route (when ranking by `walk_terrain`) or the *shortest-distance* route. Assumed straight connectors are dashed and labelled.

**Controls.**
- A "direct analysis" panel offers facility type, threshold and method, and calls the same tools as the chat.
- Manual longitude/latitude fields are validated before use.
- «استخدم موقعي» (*use my location*) asks for browser permission only after the click (`app/components/geolocate/index.html`). Denied, unavailable, timeout and unsupported cases each get an Arabic message and point to the manual options.

**Timing.** Each answer shows the time spent on tool selection, GIS execution and answer writing separately.

| Path | Total time per question |
|---|---|
| Deterministic path | 0.05–0.5 s |
| LLM path (CPU) | 60–160 s |

**Tests.**
- `tests/test_app_logic.py`: 33 tests, including 7 against the real MCP server.
- `tests/ui_check.py`: 31 checks in the live UI, driving headless Chrome. They read the turn log the app writes when `NABLUS_UI_LOG` is set.

## 7. Core questions, route features and performance (2026-12-15)

Scope is unchanged: walking access to hospitals, primary care and pharmacies. All answers, labels and errors are in Arabic.

### 7.1 The 10 core questions

They appear as clickable examples in the sidebar and also work when typed. Each example shows what it needs: 📍 a point, ⬠ a drawn polygon, 🔁 a previous search, or 🚧 a selected segment. If the input is missing, the app asks for it and calls no tool.

| # | Question (short) | Tool(s) | What is kept fixed |
|---|---|---|---|
| 1 | Nearest hospital, route, distance and time | `nearest_facility` (walk_terrain) | – |
| 2 | Nearest three clinics by walking time | `nearest_facility` k=3 | – |
| 3 | Pharmacies within 500 m by walking network | `find_facilities` network_distance | – |
| 4 | «Change it to 800 m – which were added?» | `find_facilities` | Same origin, type, network and method; only `radius_m` changes. Facility ids are compared and the added ones are listed (🆕) |
| 5 | Hospitals, clinics and pharmacies inside the drawn polygon | `find_facilities` polygon | – |
| 6 | Straight-line nearest vs walking-network nearest hospital | `compare_straight_network` | Both distances are labelled per hospital |
| 7 | Strict vs Inclusive nearest hospital | `nearest_facility` ×2 | Point, speed, method; two map layers |
| 8 | Slower speed vs normal (nearest clinic) | `nearest_facility` ×2 | Point, network, method |
| 9 | Network parts within 15 min of the nearest clinic | `service_area` | – |
| 10 | Nearest **connected** hospital when the straight-line nearest is disconnected in the modeled network | `compare_straight_network` | – |

Every comparison states the method, network and speed it used.

### 7.2 Three new features (new MCP tools)

- **Reachable facilities (`reachable_facilities`).**
  - Finds all clinics and pharmacies within N minutes (or metres) before any display limit is applied.
  - Uses the selected network, speed and terrain method.
  - Sorted by time, with type, both walking times, route distance and the total per type.
  - Routes are drawn for the first 5. A picker under the result redraws only the chosen facility's route.
  - Reference: 43 facilities within 15 min of the test point (18 primary care, 25 pharmacies). With Strict and 0.94 m/s: 31.
- **Shortest vs fastest (`compare_routes`).**
  - Same origin, hospital, network and speed. One route is optimised for distance, the other for slope-adjusted Tobler time.
  - Distance and time are measured along each route's own geometry. The two routes are drawn in different colours.
  - If they are the same path, the answer says so.
  - The hospital can be named or chosen in the direct-analysis panel. Otherwise the nearest is used and named.
- **Hypothetical road closure (`network_segment`, `closure_reroute`).**
  - In the sidebar, choose «🚧 اختيار مقطع طريق مغلق», then click a road; the nearest segment within 30 m is selected.
  - The original route is computed first. The reroute then excludes that segment in both directions, on a temporary copy of the graph, so the shared network is never changed.
  - The closed segment, the original route and the alternative route are separate layers in distinct styles.
  - Reported results: the change in distance and time, or why there is no result (origin cannot connect, destination cannot connect, no alternative). A closure that does not touch the route is reported as unaffected.
  - The closure is always labelled hypothetical.

**Polygon drawing.** A third click mode, «⬠ رسم مضلع», lets vertex clicks go to the draw tool without moving the selected point.

### 7.3 Verification

- **Automated (all pass):**
  - `tests/test_route_features.py` (41): routing of the 13 questions and their arguments; missing and invalid inputs; reachable facilities just inside and just outside the limit; same-path case; closures with and without a detour, the two cannot-connect cases, and a normal route unchanged after a closure; shared network intact; result cache.
  - `test_app_logic.py` (45) and `test_mcp_server.py` (37); phase checks 22/22, 30/30 and 50/50.
- **Live UI (`tests/ui_check.py`, headless Chrome; 63/63):**
  - every new example button;
  - walking 500 m → 800 m (11 → 19 pharmacies; inputs unchanged; the 8 added listed by id);
  - a polygon drawn with the real Leaflet.draw tool: counts equal both the GIS result for that geometry and the markers on the map;
  - comparison and closure layers toggled one at a time in the layer control;
  - a no-map question after a two-layer comparison clears the layers but keeps the point and polygon;
  - Strict / 0.94 m/s reach `reachable_facilities`;
  - the route picker;
  - segment selection by map click;
  - the closure (+0.9 min, +35 m);
  - the nearest-hospital route unchanged afterwards.
- Screenshots are in `tests/results/ui/` (`ui_08` to `ui_12` are new).

### 7.4 Performance (`tests/benchmark_response.py`; same laptop, 8 GB RAM, CPU only)

Changes made:
- `service_area`, `coverage_gaps` and `summarize_by` results are cached by all their arguments. A change in any argument recomputes.
- At startup the app warms the networks and the chat model in the background.
- In LLM mode the map and key numbers are shown as soon as the GIS step finishes, and the model writes the answer in a second phase.

The GIS result fingerprints (facility ids, distances, times, counts, coverage) are **identical** before and after for all four scenarios.

| Scenario (deterministic path) | Before: first / repeat | After: first / repeat |
|---|---|---|
| MCP server start | 6.08 s | 3.91 s |
| Nearest hospital | 6.44 s / 0.08 s | 3.03 s / 0.05 s |
| Pharmacies 500 → 800 m (walking) | 0.24 + 0.06 s / 0.06 + 0.06 s | 0.13 + 0.04 s / 0.04 + 0.04 s |
| Clinic 15-min service area | 2.34 s / 1.75 s | 1.45 s / **0.17 s** (cached) |
| Strict network, first use | 2.14 s | 2.11 s |

Start-up and first-request differences come mostly from the operating-system file cache, not from code changes. The cached service area (1.75 → 0.17 s on repeat) is a real gain.

| LLM path (routing / GIS / answer) | Before | After, deferred answer |
|---|---|---|
| Nearest hospital, 1st | 59.5 / 0.5 / 58.0 s = 118 s | Map and numbers at **11.2 s**; full answer at 53.1 s |
| Nearest hospital, 2nd | 8.1 / 0.1 / 68.1 s = 76 s | Map at **8.6 s**; answer at 33.2 s |
| Clinic service area, 1st | 14.4 / 2.4 / 51.1 s = 68 s | Map at **16.8 s**; answer at 53.2 s |
| Clinic service area, 2nd | 9.8 / 1.6 / 49.8 s = 61 s | Map at **13.1 s**; answer at 42.2 s |

**Remaining bottleneck:** the language model on the CPU, about 8–17 s to select a tool and 25–45 s to write the answer. GIS takes 0.05–1.5 s.
- The tool list grew from 7 to 12 tools, so the prompt is longer. Without the start-up warm-up, the very first LLM question took 88.8 s just to select its tool. The app's background warm-up processes this prompt prefix at start-up (1.8 s once the model is loaded).
- Model cold load from disk took 8–20 s depending on the file cache.

## 8. Natural-language locations (2026-12-15)

Users can now describe the starting point and destination in words (Arabic, Palestinian colloquial or English) instead of
clicking the map. Examples:
- «أنا عند دوار التعاون، وين أقرب صيدلية؟»
- «كم دقيقة مشي من دوار عصيرة لمستشفى الاتحاد؟»
- «وين المستشفى الانجيلي؟»
- "I'm on Omar Al-Mukhtar Street, where is the nearest clinic?"

### 8.1 How it works (beginner summary)

1. **A local list of places (gazetteer)** is built once, offline: `analysis/13b_build_place_index.py` →
   `data/processed/places/place_index.gpkg`. Each place has:
   - its names (Arabic and English), a type and one point (EPSG:28191, plus lon/lat);
   - the source of that point;
   - whether it lies in the study area and inside the routing coverage.
2. **Before any tool is chosen**, the app sends the question to the MCP tool **`resolve_location`**. It:
   - splits the question into roles: *origin* («أنا عند…», "I'm near…", «صرت عند…»), *trip origin* («من X لـ Y», «بين X و Y»),
     *destination* («لمستشفى…») or *place to show* («وين…», "where is…");
   - looks each name up in the gazetteer.
   
   **No language model is involved, and coordinates never come from a language model.**
3. **When the place is certain**, its point becomes the origin. The green marker moves, the sidebar shows «موقع الانطلاق الحالي»,
   and the rest of the question runs through the existing tools exactly as if the user had clicked that point. The tools are
   nearest, count within a radius, reachable within N minutes, and the new `route_to_facility` for a named facility. They keep
   the same network, speed and terrain settings.
4. **When it is not certain**, nothing is computed. The answer explains why, offers choices as buttons, and keeps the previous
   origin **without using it** for that question.

### 8.2 Datasets

| Dataset | New? | Used for |
|---|---|---|
| `facilities_phase2` (OSM 2026-12-13) | reused | hospitals, clinics, pharmacies as origins / destinations (158 places, same points as all GIS tools) |
| `walk_inclusive_edges` (`nablus_health.gpkg`) | reused | 326 named streets. Edges with the same name are merged; the point is the midpoint of the longest part. Lines are kept in layer `street_lines` for intersections |
| PCBS `localities` (`nablus_health.gpkg`) | reused | the 7 study localities (point = `representative_point`, identical to the old app gazetteer) |
| **OSM named places, downloaded 2026-12-15** | **new** | landmarks, squares and roundabouts, universities, schools, mosques, neighbourhoods, villages. Raw: `data/raw/osm/2026-12-15/places/` (`query.overpassql`, `response_raw.json` with 1,428 nodes, 177 ways and 1 relation, `download_manifest.json` with sha256). Same bbox as the 2026-12-13 roads download; ODbL. Script `analysis/13a_download_osm_places.py` |
| **`place_aliases.csv`** | **new, hand-written** | 36 common names that are not OSM names, for example «وسط البلد» → OSM node 4583238591 *Nablus – City Center*, or «مستشفى النجاح» → facility N4433190689. Each alias points to an **existing** facility or OSM object id, never to coordinates, and the build fails if a target is missing. |

Index contents:

| Kind | Total | Inside the routing coverage |
|---|---|---|
| Landmark | 1,436 | 1,320 |
| Street | 326 | 326 |
| Facility | 158 | 158 |
| Settlement | 105 | 89 |
| University / college | 24 | 24 |
| Neighbourhood | 17 | 17 |
| Locality | 7 | 7 |
| Square / roundabout | 6 | 6 |

No new Python dependency was added. Matching uses only the standard library (`difflib`).

### 8.3 Matching

- **Arabic normalisation:**
  - alef forms → ا;
  - ة → ه;
  - ى → ي;
  - diacritics, tatweel and bidi marks removed;
  - Arabic-Indic digits converted.
- **Word forms:** the attached prepositions ب / ل / ك / و / ف and the article ال are stripped, and a final يه is treated as يا, so «بالبلده القديمه» = «البلدة القديمة» and «رفيدية» = «رفيديا».
- **Type words** (شارع، دوار، مستشفى، صيدلية، جامعة، street, hospital, …) must agree with the place type. For example, «دوار الشهداء» does not match «قاعة الشهداء».
- **English:** English OSM names (`name:en`) and English aliases are searched; the articles "al", "el" and "the" are ignored.
- **Typos:** controlled fuzzy matching (`difflib`) is applied only to words that are not in the gazetteer.
  - A single candidate with similarity ≥ 0.80 is accepted and the answer says «تصحيح إملائي».
  - From 0.75 it is only suggested.
- **Partial names** (confidence < 0.78) are never used as a point; they are offered as suggestions.
- **Intersections:** «تقاطع شارع فيصل مع شارع حيفا» uses the nearest meeting point of the two street lines.
- **Street + landmark:** «شارع الجامعة عند الحرم القديم» resolves the landmark near that street.

### 8.4 Ambiguity rules

| Situation | Behaviour |
|---|---|
| Several places match ("An-Najah University" = 2 campuses; «مخيم عسكر» = old/new) | asks which one; option buttons; no tool runs |
| Street longer than 400 m («شارع الجامعة» 1.8 km, «شارع فيصل» 2.2 km) | asks for a landmark or intersection; options = landmarks along the street + 2 crossing streets |
| Area larger than 1.5 km, or a whole city | asks for a landmark / street |
| Area, campus or short street (approximate point) | used, but the answer says «نقطة تقريبية» and how the point was chosen (street midpoint, OSM neighbourhood node, campus centre) |
| Unknown name («دوار الشهداء» / Martyrs Square is **not mapped in OSM** here) | «لم أجد…» + suggestions if any; the old origin is kept but not used |
| Outside the study area (Jenin, Ramallah… or an OSM village outside the coverage, e.g. عينابوس) | clear message; no coordinates and no route |
| Resolved but cannot reach the network (> 160.8 m from it, e.g. Kh. Ifqas) | the existing `unsnapped_location` message; no distance or time |
| Area name and a facility with the same name («الضاحية» neighbourhood vs «صيدلية الضاحية») | the area, unless the user wrote the type word («صيدلية الضاحية») |

### 8.5 Conversation behaviour

- A text origin is **remembered**: follow-ups («وين أقرب مستشفى؟», «قديش بدي وقت لأوصله؟», «وفي صيدليات قريبة مني؟») use it.
- **A new explicit location replaces it** and clears results that belonged to the old origin, such as the last radius search. «غيّر النطاق إلى 800 متر» therefore does not reuse a search from the old point.
- A **trip origin** («من X لـ Y», «بين X و Y») is used for that question only; the remembered origin is not changed.
- **If a new location cannot be resolved, the old origin is never used silently**: nothing is computed and the answer says «لم أغيّر موقع الانطلاق ولم أستخدم الموقع السابق».
- Map click, «استخدم موقعي» (GPS) and manual coordinates still work. The latest method wins, and the sidebar shows which one set the origin.
- A short reply to a clarification (e.g. «الحرم القديم» after the «شارع الجامعة» question) is resolved near that street, and the original question is then answered.

### 8.6 New MCP tools (now 14)

- **`resolve_location(question | name, near_street)`:** read-only. It returns the roles with name, type, lon/lat, source, match method, confidence, approximate flag, nearest named street and locality, plus clarification options.
- **`route_to_facility(point, facility, …)`:** the walking route to **one named facility**. It uses the same cost and path functions as `nearest_facility` (checked: St Luke's from the reference point = 406.9 m / 5.23 min, the same as before).

### 8.7 Limitations

- The gazetteer contains only what OSM and PCBS contain. Some well-known local names are missing (e.g. «دوار الشهداء» / Martyrs Square, a name used for the city-centre square). They are reported as unknown rather than guessed. More aliases can be added to `place_aliases.csv`, but only with a verified OSM or facility id.
- Points for streets, neighbourhoods and campuses are representative points, not addresses.
- Routes can be calculated only **to** healthcare facilities (hospitals, primary care, pharmacies). Other named destinations are shown on the map without a route.
- English Hebrew-script names in OSM (settlements) are kept as they are in the data.
- Colloquial phrasing outside the cue lists (e.g. a location stated without «أنا / عند / ب…») may not be recognised. The app then behaves as before: it asks for a map point or uses the current origin, and never invents one.

### 8.8 Verification

`tests/test_location_resolution.py` runs 20 scenarios (33 test cases, all passing) through the real MCP server. Every resolved point is checked
against the index **and** its source:
- the facility in `facilities_phase2`;
- the node, or the bbox centre of a way, in the raw Overpass JSON;
- the street line;
- the PCBS polygon.

The report is in `tests/results/location/location_results.md`.

Results (2026-12-15):

| Check | Result |
|---|---|
| `test_location_resolution.py` | 33 / 33 cases pass; all resolved points identical to the index and to their source (Δ 0 m) |
| Existing pytest suites (`test_mcp_server`, `test_app_logic`, `test_route_features`) | all pass (tool count assertions updated 12 → 14) |
| Phase check scripts (environment, pedestrian rules, walk network) | 22/22, 50/50, 30/30 |
| Live UI (`tests/ui_check.py`) | 71 / 71, including 8 new text-location checks; screenshots `tests/results/ui/ui_13` … `ui_17` |
| Timing (`tests/results/benchmark/location_resolution_timing.json`) | resolution 0.2–7 ms per question in-process; ~26 ms per MCP round trip; the index loads once at warm-up |

The live UI run found two regressions that unit tests had missed; both were fixed and added as tests (S20b):
- «أوصل له» inside a "nearest" question was taken as a follow-up;
- «من موقعي» was taken as a place description.
