# Nablus Healthcare Accessibility – walking routes and access (GIS + MCP + Arabic AI)

An intelligent, GIS-based system that analyzes how easily residents of **Nablus** can access healthcare services, and studies the spatial distribution of hospitals, clinics, and pharmacies across the city.

A university GIS project about **walking routes and walking access to three facility types – hospitals, primary care clinics and pharmacies** – in the 7 PCBS localities of Nablus (Palestine). It includes:
- a validated QGIS/Python analysis: Strict and Inclusive walking networks, M0–M3 accessibility models, service areas and coverage;
- a read-only **MCP server** with 7 GIS/PCBS tools;
- an **Arabic chat-and-map website** that runs fully locally (Ollama + Qwen3 4B), with a deterministic path for clear questions.

The Ministry of Health document search (RAG) was removed on 2026-12-15. Its PDFs, scripts and test are archived in `archive/moh_document_search_2026-12-15/`; that folder is not loaded by the app and not packaged.

## Quick start (Windows)

Double-click **`run_app.bat`**. It starts Ollama if needed, then opens the app at **http://localhost:8501**.

Clear questions (nearest facility and route, counts within a radius, service areas, gaps, rankings, radius follow-ups) are answered in under a second without the language model. Other questions use Qwen3, which takes about 1–2 min on this 8 GB CPU-only laptop. Close other heavy programs for best speed.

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
.venv\Scripts\python.exe tests\e2e_arabic.py                     # 22 Arabic questions through the real LLM -> tests\results\e2e_arabic_results.*
.venv\Scripts\python.exe tests\ui_check.py tests\results\ui\ui_turns.jsonl tests\results\ui   # live UI checks (app started with NABLUS_UI_LOG)
.venv\Scripts\python.exe tests\screenshot_app.py out.png "سؤال"  # live screenshot of the running app
```

## Layout

| Folder | Contents |
|---|---|
| `data/raw/` | Original downloads (read-only): OSM, PCBS, DEMs, population grids |
| `data/processed/` | `nablus_health.gpkg`, `networks/`, `phase2/*.gpkg`, `pcbs/`, `phase4/`, `qa/` |
| `analysis/` | Numbered, reproducible scripts (01–12) |
| `mcp_server/` | MCP server (`server.py`, `service.py`, `engine.py`); see `mcp_server/README.md` |
| `app/` | `agent.py` (Ollama ↔ MCP agent), `intents.py` (deterministic Arabic routing), `presenters.py` (grounded Arabic answers, labels), `streamlit_app.py` (Arabic RTL chat and map), `components/geolocate/` («استخدم موقعي») |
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
- **AI.** A 4B model on a CPU-only laptop is slower than cloud models. All numbers come from MCP tools, never from the model.
