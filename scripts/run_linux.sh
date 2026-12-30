#!/usr/bin/env bash
# Run Pilgrim Garage from source on Linux. Extra args go to the app (e.g. --no-browser --port 7283).
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
if [ -x "$ROOT/.venv/bin/python" ]; then
  PY="$ROOT/.venv/bin/python"
else
  PY="${PYTHON:-python3}"
fi
exec "$PY" -m engine.dl2app "$@"
