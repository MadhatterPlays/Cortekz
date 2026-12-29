#!/bin/sh
# One command: installs what is missing, then starts the app at http://localhost:8000
cd "$(dirname "$0")" || exit 1
if ! command -v uv >/dev/null 2>&1; then
  echo "This project needs uv (https://docs.astral.sh/uv/). On macOS: brew install uv"; exit 1
fi
[ -f .env ] || echo "No .env found: copy .env.example to .env and add your key. Without it only local OCR runs."
PORT="${PORT:-8000}"
echo "Open http://localhost:$PORT"
exec uv run uvicorn pid.app:app --host 127.0.0.1 --port "$PORT"
