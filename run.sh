#!/bin/bash
if [ -z "${TMPDIR:-}" ] && [ -x "/usr/bin/getconf" ]; then
    TMPDIR="$(/usr/bin/getconf DARWIN_USER_TEMP_DIR 2>/dev/null || true)"
    export TMPDIR="${TMPDIR:-/tmp}"
fi

DIR="$( cd "$( dirname "${BASH_SOURCE[0]}" )" && pwd )"
cd "$DIR"

echo "🎌 Starting Anime Rich Presence..."

if [ -f "$DIR/venv/bin/python" ]; then
    PYTHON="$DIR/venv/bin/python"
else
    PYTHON="python3"
fi

echo "Using Python: $PYTHON"
"$PYTHON" anime_rich_presence.py "$@"
