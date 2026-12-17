@echo off
title Auto-Shorts AI Studio
cd /d "%~dp0"
echo Starting Auto-Shorts AI Studio on http://localhost:8000 ...
start "" http://localhost:8000
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
pause
