#!/bin/bash
set -euo pipefail

LABEL="com.anime_rich_presence.server"
PLIST_FILENAME="${LABEL}.plist"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
WATCHER_SCRIPT="$SCRIPT_DIR/discord_watcher.sh"
SERVER_SCRIPT="$SCRIPT_DIR/anime_rich_presence.py"
TRAY_SCRIPT="$SCRIPT_DIR/tray_app.py"
LOG_FILE="$HOME/Library/Logs/anime-rich-presence-http.log"
TRAY_LOG_FILE="$HOME/Library/Logs/anime-rich-presence-tray.log"
PID_FILE="$HOME/Library/Caches/anime-rich-presence.pid"

DISCORD_ONLY=false
TRAY_MODE=false
TARGET_DIR=""
UNINSTALL=false

usage() {
    cat <<EOF
Usage: $(basename "$0") [options]

Install a macOS LaunchAgent to run Anime Rich Presence automatically without a terminal.

Options:
  --discord-only       Start HTTP bridge when Discord opens and stop when it quits (checks every 15s)
  --tray               Launch the menu bar / tray app at login
  --target-dir <dir>   Write/remove the .plist in a custom directory without calling launchctl
  --uninstall          Unload and remove the LaunchAgent
  -h, --help           Show this help message
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --discord-only)
            DISCORD_ONLY=true
            shift
            ;;
        --tray)
            TRAY_MODE=true
            shift
            ;;
        --target-dir)
            TARGET_DIR="${2:-}"
            shift 2
            ;;
        --uninstall)
            UNINSTALL=true
            shift
            ;;
        -h|--help)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 1
            ;;
    esac
done

if [ "$DISCORD_ONLY" = true ] && [ "$TRAY_MODE" = true ]; then
    echo "Error: --discord-only and --tray cannot be used together." >&2
    exit 1
fi

if [ -x "$SCRIPT_DIR/venv/bin/python" ]; then
    PYTHON="$SCRIPT_DIR/venv/bin/python"
elif [ -x "/opt/homebrew/bin/python3" ]; then
    PYTHON="/opt/homebrew/bin/python3"
elif [ -x "/usr/local/bin/python3" ]; then
    PYTHON="/usr/local/bin/python3"
else
    PYTHON="python3"
fi

if [ -n "$TARGET_DIR" ]; then
    LAUNCH_DIR="$TARGET_DIR"
    USE_LAUNCHCTL=false
else
    if [ "$(uname -s)" != "Darwin" ]; then
        echo "Error: install_autostart.sh is for macOS launchd. On Windows, run install_autostart.bat." >&2
        exit 1
    fi
    LAUNCH_DIR="$HOME/Library/LaunchAgents"
    USE_LAUNCHCTL=true
fi

PLIST_PATH="$LAUNCH_DIR/$PLIST_FILENAME"

if [ "$UNINSTALL" = true ]; then
    if [ "$USE_LAUNCHCTL" = true ]; then
        launchctl bootout "gui/$(id -u)" "$PLIST_PATH" >/dev/null 2>&1 || true
    fi
    if [ -f "$PID_FILE" ]; then
        pid="$(cat "$PID_FILE" 2>/dev/null || true)"
        if [[ "$pid" =~ ^[0-9]+$ ]] && kill -0 "$pid" 2>/dev/null; then
            if ps -p "$pid" -o command= 2>/dev/null | grep -q "anime_rich_presence.py"; then
                kill -TERM "$pid" 2>/dev/null || true
            fi
        fi
        rm -f "$PID_FILE"
    fi
    if [ -f "$PLIST_PATH" ]; then
        rm -f "$PLIST_PATH"
        echo "Removed: $PLIST_PATH"
    else
        echo "Nothing to remove at: $PLIST_PATH"
    fi
    exit 0
fi

# Validate required HTTP bridge dependencies
if ! "$PYTHON" -c "import flask, flask_cors, pypresence, requests" >/dev/null 2>&1; then
    echo "Error: $PYTHON is missing required packages (flask, flask-cors, pypresence, requests)." >&2
    echo "Run: python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt" >&2
    exit 1
fi

MODE="login"
ACTIVE_LOG="$LOG_FILE"
if [ "$DISCORD_ONLY" = true ]; then
    MODE="discord-only"
    chmod +x "$WATCHER_SCRIPT"
elif [ "$TRAY_MODE" = true ]; then
    MODE="tray"
    ACTIVE_LOG="$TRAY_LOG_FILE"
    if ! "$PYTHON" -c "import pystray, PIL" >/dev/null 2>&1; then
        echo "Error: $PYTHON is missing tray packages (pystray, Pillow)." >&2
        echo "Run: $PYTHON -m pip install -r requirements-tray.txt" >&2
        exit 1
    fi
fi

mkdir -p "$LAUNCH_DIR" "$(dirname "$ACTIVE_LOG")"

"$PYTHON" -c '
import os, plistlib, subprocess, sys
label, mode, python_bin, server_script, watcher_script, tray_script, work_dir, log_file, plist_path = sys.argv[1:10]

env = {
    "PATH": "/usr/bin:/bin:/usr/sbin:/sbin:/usr/local/bin:/opt/homebrew/bin",
}
try:
    darwin_tmp = subprocess.check_output(["/usr/bin/getconf", "DARWIN_USER_TEMP_DIR"], text=True).strip()
    if darwin_tmp:
        env["TMPDIR"] = darwin_tmp
except Exception:
    if os.environ.get("TMPDIR"):
        env["TMPDIR"] = os.environ["TMPDIR"]

data = {
    "Label": label,
    "WorkingDirectory": work_dir,
    "RunAtLoad": True,
    "StandardOutPath": log_file,
    "StandardErrorPath": log_file,
    "EnvironmentVariables": env,
}

if mode == "discord-only":
    data["ProgramArguments"] = [watcher_script]
    data["StartInterval"] = 15
elif mode == "tray":
    data["ProgramArguments"] = [python_bin, tray_script]
    data["LimitLoadToSessionType"] = "Aqua"
else:
    data["ProgramArguments"] = [python_bin, server_script, "--http"]
    data["KeepAlive"] = True

with open(plist_path, "wb") as f:
    plistlib.dump(data, f)
' "$LABEL" "$MODE" "$PYTHON" "$SERVER_SCRIPT" "$WATCHER_SCRIPT" "$TRAY_SCRIPT" "$SCRIPT_DIR" "$ACTIVE_LOG" "$PLIST_PATH"

if [ "$USE_LAUNCHCTL" = true ]; then
    launchctl bootout "gui/$(id -u)" "$PLIST_PATH" >/dev/null 2>&1 || true
    launchctl bootstrap "gui/$(id -u)" "$PLIST_PATH"
fi

echo "LaunchAgent installed: $PLIST_PATH"
echo "  Mode:     $MODE"
echo "  Python:   $PYTHON"
echo "  Log file: $ACTIVE_LOG"
if [ "$USE_LAUNCHCTL" = false ]; then
    echo "  (launchctl skipped because --target-dir was used)"
fi

if [ -f "$HOME/Library/Application Support/Google/Chrome/NativeMessagingHosts/com.anime_rich_presence.host.json" ] || \
   [ -f "$HOME/Library/Application Support/BraveSoftware/Brave-Browser/NativeMessagingHosts/com.anime_rich_presence.host.json" ]; then
    echo ""
    echo "Note: Native Messaging is also installed."
    echo "To avoid two bridges competing for Discord RPC, uninstall Native Messaging with:"
    echo "  ./install_native_host.sh --uninstall"
fi
