# Nablus Healthcare Accessibility – walking routes and access (GIS + MCP + Arabic AI) 

An intelligent, GIS-based system that analyzes how easily residents of **Nablus** can access healthcare services, and studies the spatial distribution of hospitals, clinics, and pharmacies across the city.

A university GIS project about **walking routes and walking access to three facility types – hospitals, primary care clinics and pharmacies** – in the 7 PCBS localities of Nablus (Palestine). It includes:
- a validated QGIS/Python analysis: Strict and Inclusive walking networks, M0–M3 accessibility models, service areas and coverage;
- a read-only **MCP server** with 15 tools (GIS, PCBS and document search), including routes: shortest vs fastest, hypothetical road closures, facilities reachable within N minutes, and straight-line vs walking-network comparison;
- an **Arabic chat-and-map website** that runs fully locally (Ollama + Qwen3 4B), with a deterministic path for clear questions.

**Document search (RAG), added 2026-12-17:** the website also answers questions from 11 documents about Nablus, with the source, page and original quote. The documents and the search index are not stored in the repository; build them once with step 5 below. Without them, map and population questions still work.

The earlier Ministry of Health document search was removed on 2026-12-15; the app does not use it.

## Run it on a new computer (Windows)

**You need:** Windows 10 or 11, 8 GB RAM or more, about 6 GB of free disk space, and internet for the setup.

**Step 1 – Install the three programs.** Open PowerShell and run:

```powershell
winget install --id Git.Git -e
winget install --id astral-sh.uv -e
winget install --id Ollama.Ollama -e
```

Close PowerShell and open it again, so that it finds the new programs. You do not need to install Python: `uv` gets Python 3.12 for you.

**Step 2 – Download the project** (about 600 MB, with all the map data):

```powershell
cd $env:USERPROFILE\Desktop
git clone https://github.com/SarahMarmash/Nablus-Healthcare-Accessibility-Project-Roadmap.git
cd Nablus-Healthcare-Accessibility-Project-Roadmap
```

Run all the next steps inside this folder.

**Step 3 – Install the Python packages:**

```powershell
uv venv .venv --python 3.12
uv pip sync requirements.txt --python .venv\Scripts\python.exe
```

**Step 4 – Download the language model** (about 2.5 GB):

```powershell
ollama pull qwen3:4b-instruct-2507-q4_K_M
```

If it says it cannot connect, open **Ollama** from the Start menu and try again.

**Step 5 – Prepare the document search** (11 documents, about 50 MB):

```powershell
.venv\Scripts\python.exe analysis\14a_download_nablus_documents.py
.venv\Scripts\python.exe analysis\14b_build_document_index.py
```

The first command should end with `11 documents`, the second with `total passages` and a number (624 on 2026-12-17). A warning that the two UNRWA pages changed is normal, because they are live web pages.

**Step 6 – Start the website:** double-click **`run_app.bat`**, or run `.\run_app.bat`. It starts Ollama if needed. If the page does not open by itself, go to **http://localhost:8501**. Keep the black window open while you use the website.

**Next time, only step 6 is needed.** After `git pull`, repeat step 3's second command and step 5.

**If something goes wrong**

| Problem | What to do |
|---|---|
| `uv`, `git` or `ollama` is not recognized | Close PowerShell and open it again |
| `The system cannot find the path specified` when starting | Step 3 was not done in this folder |
| Document questions say the index is not built | Do step 5 |
| Map questions work, but free-form questions fail | Open Ollama from the Start menu and check step 4 |
| `Port 8501 is already in use` | The website is already running: open http://localhost:8501 |
| The website closes or is very slow | Close Chrome tabs and other heavy programs |

## Put it online (Streamlit Community Cloud)

You must be an **admin** of the repository: use your own, or a fork. At https://share.streamlit.io choose the repository, the branch, the main file `app/streamlit_app.py` and Python 3.12.

- The online version has **no language model**, because Qwen3 needs more memory than the free plan gives. Map, route and population questions work. Document questions show the original passages without a summary. Free-form questions need the version on your own computer.
- The first start downloads the 11 documents and builds the search index by itself.

## Using the website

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

## Advanced settings (optional)

**Processed data.** Everything in `data/processed/` except the document index is already in the repository, so scripts 01–13 are **not** needed to run the website. Scripts 01–09 also contain paths to the original computer's QGIS.

**Save memory on a small laptop.** Run this once, then restart Ollama:

```powershell
[Environment]::SetEnvironmentVariable("OLLAMA_MAX_LOADED_MODELS","1","User")
[Environment]::SetEnvironmentVariable("OLLAMA_NUM_PARALLEL","1","User")
```

**Other MCP clients.** The website does not use `.mcp.json`. To connect another MCP client, change `cwd` in that file to your own project folder.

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
