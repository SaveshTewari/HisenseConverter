#!/usr/bin/env bash
# Launch HisenseConverter (self-contained, offline).
set -e
cd "$(dirname "$0")"
if [ -x .venv/bin/python ]; then
    exec .venv/bin/python -m src.app
fi
exec python3 -m src.app
