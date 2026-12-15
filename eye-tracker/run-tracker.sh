#!/bin/sh
# macOS launcher for the eye tracker. Creates and prepares a local venv once.
set -eu

SCRIPT_DIR=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
VENV="$SCRIPT_DIR/.venv"

if [ ! -x "$VENV/bin/python" ]; then
    if command -v python3.14 >/dev/null 2>&1; then
        PYTHON=python3.14
    elif command -v python3 >/dev/null 2>&1; then
        PYTHON=python3
    else
        echo "Python 3.14 is required. Install it from python.org or with Homebrew." >&2
        exit 1
    fi

    PYTHON_VERSION=$($PYTHON -c 'import sys; print("%d.%d" % sys.version_info[:2])')
    case "$PYTHON_VERSION" in
        3.14) ;;
        *)
            echo "Found Python $PYTHON_VERSION. Install Python 3.14, then run this script again." >&2
            exit 1
            ;;
    esac

    "$PYTHON" -m venv "$VENV"
    "$VENV/bin/python" -m pip install --upgrade pip
    "$VENV/bin/python" -m pip install -r "$SCRIPT_DIR/requirements.txt"
fi

exec "$VENV/bin/python" "$SCRIPT_DIR/tracker.py" "$@"
