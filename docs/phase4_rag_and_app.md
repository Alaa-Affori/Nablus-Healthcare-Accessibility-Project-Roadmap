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
