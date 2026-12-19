#!/usr/bin/env sh
set -eu
cd "$(dirname "$0")"

if command -v python3 >/dev/null 2>&1; then
    PY=python3
elif command -v python >/dev/null 2>&1; then
    PY=python
else
    echo "Python 3.11+ was not found on PATH." >&2
    exit 1
fi

echo "Starting J-Emulator web editor (Ctrl+C to stop)..."
exec "$PY" -m jem serve "$@" --open
