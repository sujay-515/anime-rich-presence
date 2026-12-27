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
PID_FILE="$HOME/Library/Caches/anime-rich-presence.pid"
LOG_FILE="$HOME/Library/Logs/anime-rich-presence-http.log"

mkdir -p "$(dirname "$PID_FILE")" "$(dirname "$LOG_FILE")"

if [ -x "$SCRIPT_DIR/venv/bin/python" ]; then
    PYTHON="$SCRIPT_DIR/venv/bin/python"
elif [ -x "/opt/homebrew/bin/python3" ]; then
    PYTHON="/opt/homebrew/bin/python3"
elif [ -x "/usr/local/bin/python3" ]; then
    PYTHON="/usr/local/bin/python3"
else
    PYTHON="/usr/bin/python3"
fi

is_tracked_running() {
    [ -f "$PID_FILE" ] || return 1
    local pid
    pid="$(cat "$PID_FILE" 2>/dev/null || true)"
    [[ "$pid" =~ ^[0-9]+$ ]] || return 1
    kill -0 "$pid" 2>/dev/null || return 1
    ps -p "$pid" -o command= 2>/dev/null | grep -q "anime_rich_presence.py" || return 1
    return 0
}

discord_running=false
if pgrep -x "Discord" >/dev/null 2>&1; then
    discord_running=true
fi

if [ "$discord_running" = true ]; then
    if ! is_tracked_running; then
        nohup "$PYTHON" "$SCRIPT_DIR/anime_rich_presence.py" --http >>"$LOG_FILE" 2>&1 </dev/null &
        echo "$!" > "$PID_FILE"
    fi
else
    if is_tracked_running; then
        pid="$(cat "$PID_FILE")"
        kill -TERM "$pid" 2>/dev/null || true
        for _ in 1 2 3 4 5; do
            kill -0 "$pid" 2>/dev/null || break
            sleep 0.2
        done
    fi
    rm -f "$PID_FILE"
fi
