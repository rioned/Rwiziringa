#!/usr/bin/env bash
# Portal WebApp — launch script
# Starts the backend server on the specified port (default: 3080)

set -e
cd "$(dirname "$0")/backend"

PORT="${1:-3080}"

if [ ! -d "../.venv" ]; then
  echo "Creating virtual environment..."
  cd .. && uv venv --python 3.13 && uv pip install -r requirements.txt && cd backend
fi

echo "Starting Portal WebApp on http://0.0.0.0:$PORT"
../.venv/bin/uvicorn main:app --host 0.0.0.0 --port "$PORT" --reload
