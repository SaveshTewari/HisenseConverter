#!/usr/bin/env bash
# Launch HisenseConverter from any working directory, including through a symlink.
set -eu

SOURCE="$0"
if command -v readlink >/dev/null 2>&1; then
    RESOLVED=$(readlink -f -- "$SOURCE" 2>/dev/null || true)
    if [ -n "$RESOLVED" ]; then
        SOURCE="$RESOLVED"
    fi
fi
SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$SOURCE")" && pwd)
cd -- "$SCRIPT_DIR"

PYTHON=""
if [ -x .venv/bin/python ] && .venv/bin/python -c 'import sys' >/dev/null 2>&1; then
    PYTHON=.venv/bin/python
elif command -v python3 >/dev/null 2>&1; then
    PYTHON=python3
else
    echo "HisenseConverter: Python 3.10+ is required but no usable interpreter was found." >&2
    exit 1
fi

# Avoid writing cache files into the project when it is on read-only/removable media.
export PYTHONDONTWRITEBYTECODE=1
exec "$PYTHON" -m src.app "$@"
