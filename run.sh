#!/usr/bin/env sh
# Sets everything up on first use, then starts Freevox on http://localhost:8000
# To change a forgotten password: ./run.sh reset-password EMAIL
set -e
cd "$(dirname "$0")"
if [ -f .env ]; then set -a; . ./.env; set +a; fi
command -v ffmpeg >/dev/null || { echo "Install ffmpeg first (macOS: brew install ffmpeg, Ubuntu: sudo apt install ffmpeg)"; exit 1; }
[ -d .venv ] || python3 -m venv .venv
.venv/bin/pip install -q -r requirements.txt
if [ "$1" = reset-password ]; then exec .venv/bin/python -m app.admin "$@"; fi
.venv/bin/python -m app.models
exec .venv/bin/uvicorn app.main:app --port "${PORT:-8000}"
