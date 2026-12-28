@echo off
rem Sets everything up on first use, then starts Freevox on http://localhost:8000
rem To change a forgotten password: run.bat reset-password EMAIL
cd /d "%~dp0"
where ffmpeg >nul 2>nul || (echo Install ffmpeg first: winget install Gyan.FFmpeg   Then open a new window and try again. & exit /b 1)
if not exist .venv\Scripts\python.exe (
  where python >nul 2>nul || (echo Install Python 3.11 or newer first: winget install Python.Python.3.13 & exit /b 1)
  python -m venv .venv || exit /b 1
)
.venv\Scripts\python -m pip install -q -r requirements.txt || exit /b 1
if "%~1"=="reset-password" (
  .venv\Scripts\python -m app.admin %*
  exit /b
)
.venv\Scripts\python -m app.models || exit /b 1
if "%PORT%"=="" set PORT=8000
.venv\Scripts\python -m uvicorn app.main:app --port %PORT%
