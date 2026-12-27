#!/bin/bash
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$SCRIPT_DIR"

print_menu() {
    cat <<'EOF'
Anime Rich Presence Setup

  1) Native Messaging     Starts only on anime tabs (Brave/Chrome/Arc/Edge, zero terminal)
  2) Menu Bar / Tray App  Clickable icon to start/stop/clear (optional login autostart)
  3) Background Autostart Runs silently on macOS (at login or only while Discord is open)
  4) Manual (./run.sh)    Classic terminal mode, installs nothing extra
  5) Uninstall            Remove Native Messaging and/or macOS Autostart
EOF
}

usage() {
    cat <<EOF
Usage: $(basename "$0") [--list] [-h|--help]

Interactive launcher setup for Anime Rich Presence.
EOF
}

case "${1:-}" in
    --list)
        print_menu
        exit 0
        ;;
    -h|--help)
        usage
        exit 0
        ;;
    "")
        ;;
    *)
        echo "Unknown option: $1" >&2
        usage >&2
        exit 1
        ;;
esac

ensure_venv() {
    if [ ! -x "$SCRIPT_DIR/venv/bin/python" ]; then
        echo "Creating virtual environment..."
        python3 -m venv "$SCRIPT_DIR/venv"
    fi
    if ! "$SCRIPT_DIR/venv/bin/python" -c "import flask, flask_cors, pypresence, requests" >/dev/null 2>&1; then
        echo "Installing core dependencies..."
        "$SCRIPT_DIR/venv/bin/pip" install -r "$SCRIPT_DIR/requirements.txt"
    fi
}

ensure_tray_deps() {
    if ! "$SCRIPT_DIR/venv/bin/python" -c "import pystray, PIL" >/dev/null 2>&1; then
        echo "Installing tray dependencies..."
        "$SCRIPT_DIR/venv/bin/pip" install -r "$SCRIPT_DIR/requirements-tray.txt"
    fi
}

print_menu
echo ""
printf "Choose an option [1-5]: "
read -r choice

case "$choice" in
    1)
        ensure_venv
        printf "Browser (auto, brave, chrome, arc, edge, all) [auto]: "
        read -r browser
        browser="${browser:-auto}"
        "$SCRIPT_DIR/install_native_host.sh" --browser "$browser"
        ;;
    2)
        ensure_venv
        ensure_tray_deps
        if [ "$(uname -s)" = "Darwin" ]; then
            printf "Auto-start the menu bar app on login? [y/N]: "
            read -r autostart_tray
            if [[ "$autostart_tray" =~ ^[Yy]$ ]]; then
                "$SCRIPT_DIR/install_autostart.sh" --tray
            else
                echo "Done. Launch anytime with: ./run_tray.sh"
            fi
        else
            echo "Done. Launch anytime with: ./run_tray.sh"
        fi
        ;;
    3)
        ensure_venv
        if [ "$(uname -s)" != "Darwin" ]; then
            echo "macOS LaunchAgents are only supported on macOS. On Windows, run install_autostart.bat." >&2
            exit 1
        fi
        printf "Run at login (1) or only while Discord is open (2)? [1]: "
        read -r bg_mode
        if [ "${bg_mode:-1}" = "2" ]; then
            "$SCRIPT_DIR/install_autostart.sh" --discord-only
        else
            "$SCRIPT_DIR/install_autostart.sh"
        fi
        ;;
    4)
        ensure_venv
        echo "Ready. Start the bridge anytime with: ./run.sh"
        ;;
    5)
        printf "Remove Native Messaging (1), macOS Autostart (2), or both (3)? [3]: "
        read -r rm_choice
        rm_choice="${rm_choice:-3}"
        if [ "$rm_choice" = "1" ] || [ "$rm_choice" = "3" ]; then
            "$SCRIPT_DIR/install_native_host.sh" --browser all --uninstall || true
        fi
        if [ "$rm_choice" = "2" ] || [ "$rm_choice" = "3" ]; then
            if [ "$(uname -s)" = "Darwin" ]; then
                "$SCRIPT_DIR/install_autostart.sh" --uninstall || true
            fi
        fi
        ;;
    *)
        echo "Invalid choice: $choice" >&2
        exit 1
        ;;
esac
