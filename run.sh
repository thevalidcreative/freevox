#!/usr/bin/env sh
# Sets everything up on first use, then starts Freevox on http://localhost:8000
set -e
cd "$(dirname "$0")"
command -v ffmpeg >/dev/null || { echo "Install ffmpeg first (macOS: brew install ffmpeg, Ubuntu: sudo apt install ffmpeg)"; exit 1; }
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
.venv/bin/python -m app.models
exec .venv/bin/uvicorn app.main:app --port "${PORT:-8000}"
