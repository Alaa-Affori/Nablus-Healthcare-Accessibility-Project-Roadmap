# Nablus Healthcare Accessibility – GIS + MCP + RAG + Arabic AI

An intelligent, GIS-based system that analyzes how easily residents of **Nablus** can access healthcare services, and studies the spatial distribution of hospitals, clinics, and pharmacies across the city.

A university GIS project that analyses walking access to healthcare in the 7 PCBS localities of Nablus (Palestine). It includes:
- a validated QGIS/Python analysis: walking networks, M0–M3 accessibility models, service areas and coverage;
- a read-only **MCP server** with 8 tools;
- a **document index (RAG)** built from official Ministry of Health reports;
- an **Arabic chat-and-map application** that runs fully locally (Ollama + Qwen3 4B).

## Quick start (Windows)

Double-click **`run_app.bat`**. It starts Ollama if needed, then opens the app at **http://localhost:8501**.

For best speed on this 8 GB laptop, close other heavy programs. The first question takes about 1–1.5 min while the model loads from D:; after that, answers take about 20–60 s.

## Full setup from scratch

```powershell
# 1. Python environment (project .venv, Python 3.12, managed by uv; caches on D:)
$env:UV_CACHE_DIR="D:\cache\uv"
uv venv .venv --python 3.12
uv pip sync requirements.txt --python .venv\Scripts\python.exe

# 2. Ollama (local only). Persistent user variables, then restart Ollama from the Start menu
[Environment]::SetEnvironmentVariable("OLLAMA_MODELS","D:\ollama\models","User")
[Environment]::SetEnvironmentVariable("OLLAMA_MAX_LOADED_MODELS","1","User")
[Environment]::SetEnvironmentVariable("OLLAMA_NUM_PARALLEL","1","User")
ollama pull qwen3:4b-instruct-2507-q4_K_M   # chat + tool calling (non-thinking)
ollama pull bge-m3                          # multilingual embeddings
# (qwen3:4b, the thinking-only variant, is also installed but not used by default; see docs/phase4_rag_and_app.md)

# 3. Data products (already built; each script refuses to overwrite its outputs)
.venv\Scripts\python.exe analysis\11_import_pcbs.py          # PCBS import + locality crosswalk
.venv\Scripts\python.exe analysis\12_phase4_indicators.py    # A1/A4/A5 tables
.venv\Scripts\python.exe analysis\13_acquire_documents.py    # MoH PDFs -> data/raw/documents/<date>/
.venv\Scripts\python.exe analysis\14_build_rag_index.py      # BGE-M3 index -> data/processed/rag_index/ (~11 min on CPU)

# 4. Run
.venv\Scripts\python.exe -m streamlit run app\streamlit_app.py --server.address 127.0.0.1
```

**Configuration** (environment variables):

| Variable | Default | Meaning |
|---|---|---|
| `NABLUS_OLLAMA_URL` | `http://127.0.0.1:11434` | Ollama endpoint. Never expose Ollama publicly; for a remote Ollama use an SSH tunnel or VPN (see docs) |
| `NABLUS_CHAT_MODEL` | `qwen3:4b-instruct-2507-q4_K_M` | Chat and tool-calling model |
| `NABLUS_NUM_CTX` | `4096` | Chat context window |
| `NABLUS_EMBED_MODEL` | `bge-m3` | Embedding model |

## Tests

```powershell
.venv\Scripts\python.exe -m pytest tests\test_mcp_server.py -v   # 37 tests: real MCP client + reproduction of validated GIS results
.venv\Scripts\python.exe -m pytest tests\test_rag.py -v          # retrieval quality (needs Ollama)
.venv\Scripts\python.exe tests\e2e_arabic.py                     # 26 Arabic questions through the real LLM -> tests\results\e2e_arabic_results.*
.venv\Scripts\python.exe tests\screenshot_app.py out.png "سؤال"  # live screenshot of the running app
```

## Layout

| Folder | Contents |
|---|---|
| `data/raw/` | Original downloads (read-only): OSM, PCBS, DEMs, population grids, MoH PDFs |
| `data/processed/` | `nablus_health.gpkg`, `phase2/*.gpkg`, `pcbs/`, `phase4/`, `rag_index/`, `qa/` |
| `analysis/` | Numbered, reproducible scripts (01–14) |
| `mcp_server/` | MCP server (`server.py`, `service.py`, `engine.py`, `rag.py`, `documents.py`); see `mcp_server/README.md` |
| `app/` | `agent.py` (Ollama ↔ MCP agent) and `streamlit_app.py` (Arabic RTL chat and map) |
| `tests/` | Tests, MCP client harness, end-to-end Arabic set, screenshot tool; results in `tests/results/` |
| `docs/` | Data sources, methodology, limitations, Phase 4 design (`phase4_rag_and_app.md`) |
| `qgis/` | `nablus_health_access.qgz` (12 layouts) |
| `outputs/` | Maps, charts, app screenshots |

## Key limitations

- **Reference dates differ.** Population is the **PCBS 2020 projection**; roads and facilities are **OpenStreetMap 2026-12-13**.
- **Walking only.** Accessibility is modelled; it does not establish safety, legal access or service availability.
- **Facilities.** Operating status and operators are mostly unknown.
- **Coverage gaps** are population, not residential land.
- **Documents.** The 2021 MoH report has no extractable Nablus-specific text (governorate tables are images). 5 garbled pages are excluded.
- **AI.** A 4B model on a CPU-only laptop is slower than cloud models. All numbers come from MCP tools, never from the model.
