# Nablus Healthcare Accessibility – walking routes and access (GIS + MCP + Arabic AI) 

An intelligent, GIS-based system that analyzes how easily residents of **Nablus** can access healthcare services, and studies the spatial distribution of hospitals, clinics, and pharmacies across the city.

A university GIS project about **walking routes and walking access to three facility types – hospitals, primary care clinics and pharmacies** – in the 7 PCBS localities of Nablus (Palestine). It includes:
- a validated QGIS/Python analysis: Strict and Inclusive walking networks, M0–M3 accessibility models, service areas and coverage;
- a read-only **MCP server** with 15 tools (GIS, PCBS and document search), including routes: shortest vs fastest, hypothetical road closures, facilities reachable within N minutes, and straight-line vs walking-network comparison;
- an **Arabic chat-and-map website** that runs fully locally (Ollama + Qwen3 4B), with a deterministic path for clear questions.

**Document search (RAG), added 2026-12-17:** the website also answers questions from 11 documents about Nablus, with the source, page and original quote. The documents and the search index are not stored in the repository; build them once with steps 14a and 14b below. Without them, map and population questions still work.

The earlier Ministry of Health document search was removed on 2026-12-15 and is archived in `archive/moh_document_search_2026-12-15/`; the app does not load it.

## Quick start (Windows)

Double-click **`run_app.bat`**. It starts Ollama if needed, then opens the app at **http://localhost:8501**.

Clear questions (nearest facility and route, counts within a radius or a drawn polygon, service areas, gaps, rankings, radius follow-ups, the comparisons, reachable facilities, shortest vs fastest, closures) are answered in under a second, or about 1.5 s for a cold 15-min service area, without the language model. Other questions use Qwen3: the map and the key numbers appear as soon as the GIS step finishes (about 9–17 s), and the model then writes the full Arabic answer (about 35–55 s in total on this 8 GB CPU-only laptop). Close other heavy programs for best speed.

**What you can ask.** The sidebar lists 10 core questions plus 3 route features as clickable examples. Each one shows what it needs: 📍 a point, ⬠ a drawn polygon, 🔁 a previous search, or 🚧 a selected road segment. If something is missing, the app says so in Arabic.
- Nearest hospital with route, distance and time; nearest 3 clinics.
- Pharmacies within 500 m by walking network, then «change it to 800 m»: the same search is repeated and the **added** pharmacies are listed.
- Counts inside a drawn polygon.
- Straight-line vs walking-network nearest hospital; Strict vs Inclusive; slower vs normal speed.
- Network parts within 15 min of a clinic; nearest **connected** hospital.
- **Reachable facilities** within N minutes, with a route picker.
- **Shortest vs fastest** route to one hospital.
- **Hypothetical road closure**: choose «🚧 اختيار مقطع طريق مغلق» in the sidebar, click a road, then ask. Only that simulation is affected; the shared network never changes.

## Full setup from scratch

```powershell
# 1. Python environment (project .venv, Python 3.12, managed by uv; caches on D:)
uv venv .venv --python 3.12
uv pip sync requirements.txt --python .venv\Scripts\python.exe

# 2. Ollama (local only). Persistent user variables, then restart Ollama from the Start menu
[Environment]::SetEnvironmentVariable("OLLAMA_MODELS","$env:USERPROFILE\.ollama\models","User")
[Environment]::SetEnvironmentVariable("OLLAMA_MAX_LOADED_MODELS","1","User")
[Environment]::SetEnvironmentVariable("OLLAMA_NUM_PARALLEL","1","User")
ollama pull qwen3:4b-instruct-2507-q4_K_M   # chat + tool calling (non-thinking); no embedding model is needed
# (qwen3:4b, the thinking-only variant, is also installed but not used by default; see docs/phase4_rag_and_app.md)

# 3. Data products (already built; each script refuses to overwrite its outputs)
.venv\Scripts\python.exe analysis\11_import_pcbs.py          # PCBS import + locality crosswalk
.venv\Scripts\python.exe analysis\12_phase4_indicators.py    # A1/A4/A5 tables

# Document search: download the 11 documents, then build the index (needed once on every computer)
.venv\Scripts\python.exe analysis\14a_download_nablus_documents.py
.venv\Scripts\python.exe analysis\14b_build_document_index.py

# 4. Run
.venv\Scripts\python.exe -m streamlit run app\streamlit_app.py --server.address 127.0.0.1
```

**Configuration** (environment variables):

| Variable | Default | Meaning |
|---|---|---|
| `NABLUS_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama endpoint. Never expose Ollama publicly; for a remote Ollama use an SSH tunnel or VPN (see docs) |
| `NABLUS_CHAT_MODEL` | `qwen3:4b-instruct-2507-q4_K_M` | Chat and tool-calling model |
| `NABLUS_NUM_CTX` | `4096` | Chat context window |
| `NABLUS_UI_LOG` | (unset) | Optional: path of a JSONL file where the app records every turn (used by `tests/ui_check.py`) |

## Tests

```powershell
.venv\Scripts\python.exe -m pytest tests\test_mcp_server.py -v   # 37 tests: real MCP client + reproduction of validated GIS results
.venv\Scripts\python.exe -m pytest tests\test_app_logic.py -v    # Arabic routing, follow-ups, settings, scope, map layers (+ real MCP server)
.venv\Scripts\python.exe -m pytest tests\test_route_features.py -v   # 41 tests: 13 example questions, reachable limits, shortest vs fastest, closures
.venv\Scripts\python.exe -m pytest tests\test_location_resolution.py -v   # 20 text-location scenarios (33 cases; Arabic/colloquial/English), coordinates checked against source data
.venv\Scripts\python.exe tests\benchmark_response.py after --llm    # timings (routing / GIS / answer, first vs repeat) + result fingerprints
.venv\Scripts\python.exe tests\e2e_arabic.py                     # 22 Arabic questions through the real LLM -> tests\results\e2e_arabic_results.*
.venv\Scripts\python.exe tests\ui_check.py tests\results\ui\ui_turns.jsonl tests\results\ui   # 71 live UI checks incl. 8 text-location checks (app started with NABLUS_UI_LOG)
.venv\Scripts\python.exe tests\screenshot_app.py out.png "سؤال"  # live screenshot of the running app
```

## Layout

| Folder | Contents |
|---|---|
| `data/raw/` | Original downloads (read-only): OSM, PCBS, DEMs, population grids |
| `data/processed/` | `nablus_health.gpkg`, `networks/`, `phase2/*.gpkg`, `pcbs/`, `phase4/`, `qa/` |
| `analysis/` | Numbered, reproducible scripts (01–13; 13a/13b = OSM named places download + offline place index) |
| `mcp_server/` | MCP server (`server.py`, `service.py`, `engine.py`); see `mcp_server/README.md` |
| `app/` | `agent.py` (Ollama ↔ MCP agent), `intents.py` (deterministic Arabic routing), `locations.py` (places named in the chat → origin / destination), `presenters.py` (grounded Arabic answers, labels), `streamlit_app.py` (Arabic RTL chat and map), `components/geolocate/` («استخدم موقعي») |
| `archive/` | Retired material, not used by the app: MoH PDFs + document-search code (2026-12-15) |
| `tests/` | Tests, MCP client harness, end-to-end Arabic set, screenshot tool; results in `tests/results/` |
| `docs/` | Data sources, methodology, limitations, Phase 4 design (`phase4_rag_and_app.md`, including the scope change) |
| `qgis/` | `nablus_health_access.qgz` (12 layouts) |
| `outputs/` | Maps, charts, app screenshots |

## Key limitations

- **Reference dates differ.** Population is the **PCBS 2020 projection**; roads and facilities are **OpenStreetMap 2026-12-13**.
- **Walking only.** Accessibility is modelled; it does not establish safety, legal access or service availability.
- **Facilities.** Operating status and operators are mostly unknown.
- **Coverage gaps** are population, not residential land.
- **Scope.** The website covers hospitals, primary care clinics and pharmacies only (dentists exist in the GIS data but are not offered by the site).
- **Places named in the chat** are looked up in an offline gazetteer (OSM 2026-12-15 + PCBS + 36 verified aliases). Names not in OSM (e.g. «دوار الشهداء») are reported as unknown, never guessed; long streets and ambiguous names trigger a question. See `docs/phase4_rag_and_app.md` §8.
- **AI.** A 4B model on a CPU-only laptop is slower than cloud models. All numbers come from MCP tools, never from the model.
