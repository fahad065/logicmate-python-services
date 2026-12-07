#!/usr/bin/env bash
# Start the job service on this computer (port 8001), for a backend running
# locally with PYTHON_SERVICE_URL=http://localhost:8001.
# Picks the newest Python it finds (3.11 recommended, 3.9 is the minimum),
# creates .venv on first run and installs/updates requirements when they change.
set -euo pipefail
cd "$(dirname "$0")"

PY=""
for c in python3.12 python3.11 python3.10 python3 python; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c 'import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)' 2>/dev/null; then PY="$c"; break; fi
done
[ -n "$PY" ] || { echo "Python 3.9+ not found. On a Mac: brew install python@3.11"; exit 1; }

if [ ! -x .venv/bin/python ]; then
  echo "Creating .venv with $("$PY" --version)"
  "$PY" -m venv .venv
fi
if [ ! -f .venv/.req-stamp ] || ! cmp -s requirements.txt .venv/.req-stamp; then
  .venv/bin/pip install -q --upgrade pip
  .venv/bin/pip install -q -r requirements.txt
  cp requirements.txt .venv/.req-stamp
fi

[ -f .env ] || echo "Note: no .env here — copy .env.example to .env and set PIPELINE_SECRET and BACKEND_API_URL."
echo "Job service on http://localhost:8001 ($(.venv/bin/python --version)) — Ctrl+C to stop"
exec .venv/bin/python -m uvicorn main:app --port 8001 --reload
