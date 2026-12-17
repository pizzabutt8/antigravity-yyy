Set-Location $PSScriptRoot
Write-Host "Starting Auto-Shorts AI Studio on http://localhost:8000 ..." -ForegroundColor Cyan
Start-Process "http://localhost:8000"
python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
