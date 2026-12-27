#!/bin/bash
set -euo pipefail

export PATH="/usr/bin:/bin:/usr/sbin:/sbin:${PATH:-}"

if [ -z "${TMPDIR:-}" ]; then
    if [ -x "/usr/bin/getconf" ]; then
        TMPDIR="$(/usr/bin/getconf DARWIN_USER_TEMP_DIR 2>/dev/null || true)"
    fi
    export TMPDIR="${TMPDIR:-/tmp}"
fi

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"

if [ -x "$SCRIPT_DIR/venv/bin/python" ]; then
    PYTHON="$SCRIPT_DIR/venv/bin/python"
elif [ -x "/opt/homebrew/bin/python3" ]; then
    PYTHON="/opt/homebrew/bin/python3"
elif [ -x "/usr/local/bin/python3" ]; then
    PYTHON="/usr/local/bin/python3"
else
    PYTHON="/usr/bin/python3"
fi

exec "$PYTHON" "$SCRIPT_DIR/anime_rich_presence.py" --native
