#!/bin/bash
set -euo pipefail

HOST_NAME="com.anime_rich_presence.host"
SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
NATIVE_HOST_SCRIPT="$SCRIPT_DIR/native_host.sh"
EXTENSION_MANIFEST="$SCRIPT_DIR/browser-extension/manifest.json"
MANIFEST_FILENAME="${HOST_NAME}.json"

BROWSER="auto"
EXTENSION_ID=""
TARGET_DIR=""
UNINSTALL=false

usage() {
    cat <<EOF
Usage: $(basename "$0") [options]

Options:
  --browser <name>       brave | chrome | arc | edge | chromium | vivaldi | all (default: auto)
  --extension-id <id>    Override the extension ID (default: derived from manifest.json "key")
  --target-dir <dir>     Install/uninstall manifest in a custom directory
  --uninstall            Remove ${MANIFEST_FILENAME} from target directories
  -h, --help             Show this help message
EOF
}

while [ $# -gt 0 ]; do
    case "$1" in
        --browser)
            BROWSER="${2:-}"
            shift 2
            ;;
        --extension-id)
            EXTENSION_ID="${2:-}"
            shift 2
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

# Pick Python binary for validation and JSON generation
if [ -x "$SCRIPT_DIR/venv/bin/python" ]; then
    PYTHON="$SCRIPT_DIR/venv/bin/python"
elif [ -x "/opt/homebrew/bin/python3" ]; then
    PYTHON="/opt/homebrew/bin/python3"
elif [ -x "/usr/local/bin/python3" ]; then
    PYTHON="/usr/local/bin/python3"
else
    PYTHON="python3"
fi

get_browser_dir() {
    local name="$1"
    if [ "$(uname -s)" = "Darwin" ]; then
        case "$name" in
            brave)    echo "$HOME/Library/Application Support/BraveSoftware/Brave-Browser/NativeMessagingHosts" ;;
            chrome)   echo "$HOME/Library/Application Support/Google/Chrome/NativeMessagingHosts" ;;
            arc)      echo "$HOME/Library/Application Support/Arc/User Data/NativeMessagingHosts" ;;
            edge)     echo "$HOME/Library/Application Support/Microsoft Edge/NativeMessagingHosts" ;;
            chromium) echo "$HOME/Library/Application Support/Chromium/NativeMessagingHosts" ;;
            vivaldi)  echo "$HOME/Library/Application Support/Vivaldi/NativeMessagingHosts" ;;
            *)        echo "" ;;
        esac
    else
        case "$name" in
            brave)    echo "$HOME/.config/BraveSoftware/Brave-Browser/NativeMessagingHosts" ;;
            chrome)   echo "$HOME/.config/google-chrome/NativeMessagingHosts" ;;
            edge)     echo "$HOME/.config/microsoft-edge/NativeMessagingHosts" ;;
            chromium) echo "$HOME/.config/chromium/NativeMessagingHosts" ;;
            vivaldi)  echo "$HOME/.config/vivaldi/NativeMessagingHosts" ;;
            *)        echo "" ;;
        esac
    fi
}

declare -a TARGET_DIRS=()
add_target_dir() {
    local candidate="$1"
    [ -z "$candidate" ] && return
    local existing
    for existing in "${TARGET_DIRS[@]:-}"; do
        [ "$existing" = "$candidate" ] && return
    done
    TARGET_DIRS+=("$candidate")
}

if [ -n "$TARGET_DIR" ]; then
    add_target_dir "$TARGET_DIR"
elif [ "$BROWSER" = "all" ]; then
    for b in brave chrome arc edge chromium vivaldi; do
        add_target_dir "$(get_browser_dir "$b")"
    done
elif [ "$BROWSER" = "auto" ]; then
    for b in brave chrome arc edge chromium vivaldi; do
        d="$(get_browser_dir "$b")"
        if [ -n "$d" ]; then
            parent_dir="$(dirname "$d")"
            if [ -d "$parent_dir" ] || [ -d "$d" ]; then
                add_target_dir "$d"
                # On macOS, Brave Core overrides DIR_USER_NATIVE_MESSAGING to Google/Chrome/NativeMessagingHosts
                if [ "$b" = "brave" ]; then
                    add_target_dir "$(get_browser_dir chrome)"
                fi
            fi
        fi
    done
    if [ ${#TARGET_DIRS[@]} -eq 0 ]; then
        # Default to Brave + Chrome if auto-detection cannot inspect Application Support
        add_target_dir "$(get_browser_dir brave)"
        add_target_dir "$(get_browser_dir chrome)"
    fi
else
    d="$(get_browser_dir "$BROWSER")"
    if [ -z "$d" ]; then
        echo "Unsupported browser: $BROWSER" >&2
        exit 1
    fi
    add_target_dir "$d"
    # On macOS, Brave Core reads native messaging manifests from Google/Chrome/NativeMessagingHosts
    if [ "$BROWSER" = "brave" ]; then
        add_target_dir "$(get_browser_dir chrome)"
    fi
fi

if [ "$UNINSTALL" = true ]; then
    removed=0
    for dir in "${TARGET_DIRS[@]}"; do
        dest="$dir/$MANIFEST_FILENAME"
        if [ -f "$dest" ]; then
            rm -f "$dest"
            echo "Removed: $dest"
            removed=$((removed + 1))
        fi
    done
    echo "Done ($removed manifest(s) removed)."
    exit 0
fi

# Validate dependencies in the selected Python environment
if ! "$PYTHON" -c "import pypresence, requests" >/dev/null 2>&1; then
    echo "Error: $PYTHON is missing required packages (pypresence, requests)." >&2
    echo "Run: python3 -m venv venv && source venv/bin/activate && pip install -r requirements.txt" >&2
    exit 1
fi

chmod +x "$NATIVE_HOST_SCRIPT"

if [ -z "$EXTENSION_ID" ]; then
    EXTENSION_ID="$("$PYTHON" -c '
import base64, hashlib, json, sys
with open(sys.argv[1], "r", encoding="utf-8") as f:
    manifest = json.load(f)
key = manifest.get("key")
if not key:
    sys.exit("manifest.json does not contain a \"key\" field; pass --extension-id manually.")
digest = hashlib.sha256(base64.b64decode(key)).hexdigest()[:32]
print("".join(chr(ord("a") + int(c, 16)) for c in digest))
' "$EXTENSION_MANIFEST")"
fi

if ! [[ "$EXTENSION_ID" =~ ^[a-p]{32}$ ]]; then
    echo "Error: Invalid extension ID '$EXTENSION_ID' (expected 32 lowercase characters a-p)." >&2
    exit 1
fi

installed=0
for dir in "${TARGET_DIRS[@]}"; do
    mkdir -p "$dir"
    dest="$dir/$MANIFEST_FILENAME"
    "$PYTHON" -c '
import json, sys
host_name, host_path, ext_id, dest = sys.argv[1:5]
payload = {
    "name": host_name,
    "description": "Anime Rich Presence Discord RPC bridge",
    "path": host_path,
    "type": "stdio",
    "allowed_origins": [f"chrome-extension://{ext_id}/"],
}
with open(dest, "w", encoding="utf-8") as f:
    json.dump(payload, f, indent=2)
    f.write("\n")
' "$HOST_NAME" "$NATIVE_HOST_SCRIPT" "$EXTENSION_ID" "$dest"
    echo "Installed: $dest"
    installed=$((installed + 1))
done

if [ "$(uname -s)" = "Darwin" ]; then
    LOG_PATH="$HOME/Library/Logs/anime-rich-presence.log"
else
    LOG_PATH="$HOME/.local/state/anime-rich-presence.log"
fi

echo ""
echo "Native Messaging host installed ($installed browser path(s))."
echo "  Host name:    $HOST_NAME"
echo "  Host script:  $NATIVE_HOST_SCRIPT"
echo "  Extension ID: $EXTENSION_ID"
echo "  Python:       $PYTHON"
echo "  Log file:     $LOG_PATH"
echo ""
echo "Next steps:"
echo "  1. Open brave://extensions (or chrome://extensions) and reload the Anime Rich Presence extension."
echo "  2. Confirm its ID matches: $EXTENSION_ID"
echo "  3. Stop any running ./run.sh terminal server — your browser will now auto-start the bridge on anime tabs."
