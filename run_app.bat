@echo off
REM Nablus healthcare accessibility - Arabic chat and map (Phase 4.3)
REM Starts Ollama if needed (local only, 127.0.0.1) and the Streamlit app on http://localhost:8501
cd /d "%~dp0"
set NABLUS_OLLAMA_URL=http://127.0.0.1:11434
set NABLUS_CHAT_MODEL=qwen3:4b-instruct-2507-q4_K_M
set NABLUS_NUM_CTX=4096
set PYTHONIOENCODING=utf-8
curl -s http://127.0.0.1:11434/api/version >nul 2>&1
if errorlevel 1 (
  echo Starting Ollama ...
  start "" "%LOCALAPPDATA%\Programs\Ollama\ollama app.exe"
  timeout /t 8 >nul
)
echo Close Chrome tabs / other heavy programs for best speed (8 GB RAM).
".venv\Scripts\python.exe" -m streamlit run app\streamlit_app.py --server.address 127.0.0.1 --server.port 8501 --browser.gatherUsageStats false
pause
