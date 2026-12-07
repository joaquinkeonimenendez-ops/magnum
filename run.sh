#!/usr/bin/env sh
# one-command launcher for macOS and Linux: ./run.sh [command]
set -e
cd "$(dirname "$0")"

if command -v uv >/dev/null 2>&1; then
    exec uv run magnum "$@"
fi

PYTHON=$(command -v python3 || command -v python || true)
if [ -z "$PYTHON" ]; then
    echo "Magnum needs Python 3.11 or newer: https://www.python.org/downloads/"
    exit 1
fi

if [ ! -x .venv/bin/magnum ]; then
    echo "First run: installing Magnum into .venv (about a minute)..."
    "$PYTHON" -m venv .venv
    .venv/bin/python -m pip install --quiet --upgrade pip
    .venv/bin/python -m pip install --quiet -e .
fi
exec .venv/bin/magnum "$@"
