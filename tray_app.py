#!/usr/bin/env python3
"""
Anime Rich Presence - Cross-Platform Menu Bar / System Tray App
Wraps the local HTTP bridge in a lightweight tray icon with Start/Stop,
Clear Activity, live Discord status, and Log access.
"""

import argparse
import logging
import os
import subprocess
import sys
import threading

try:
    import pystray
    from PIL import Image, ImageDraw
except ImportError:
    print(
        "Missing tray dependencies (pystray, Pillow).\n"
        "Install them with:\n"
        "  pip install -r requirements-tray.txt",
        file=sys.stderr,
    )
    sys.exit(1)

from anime_rich_presence import EnhancedAnimeRichPresence

SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ICON_DIR = os.path.join(SCRIPT_DIR, "browser-extension", "icons")


def get_log_path():
    if sys.platform == "darwin":
        return os.path.expanduser("~/Library/Logs/anime-rich-presence-tray.log")
    if sys.platform == "win32":
        base = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(base, "AnimeRichPresence", "tray.log")
    return os.path.expanduser("~/.local/state/anime-rich-presence-tray.log")


def configure_tray_logging(log_path, verbose=False):
    handlers = []
    try:
        os.makedirs(os.path.dirname(log_path), exist_ok=True)
        handlers.append(logging.FileHandler(log_path, encoding="utf-8"))
    except OSError:
        handlers.append(logging.StreamHandler(sys.stderr))

    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s - %(levelname)s - %(message)s",
        datefmt="%H:%M:%S",
        handlers=handlers,
        force=True,
    )
    if not verbose:
        logging.getLogger("werkzeug").setLevel(logging.WARNING)


def load_tray_icons():
    """Load status icons from browser-extension/icons with Pillow fallbacks."""
    fallback_colors = {
        "active": (34, 197, 94, 255),
        "standby": (245, 158, 11, 255),
        "dim": (100, 116, 139, 255),
    }
    icons = {}
    for mode, color in fallback_colors.items():
        path = os.path.join(ICON_DIR, f"icon-{mode}-48.png")
        if os.path.exists(path):
            try:
                icons[mode] = Image.open(path).convert("RGBA")
                continue
            except Exception:
                pass
        img = Image.new("RGBA", (48, 48), (0, 0, 0, 0))
        draw = ImageDraw.Draw(img)
        draw.ellipse((6, 6, 42, 42), fill=color)
        icons[mode] = img
    return icons


class AnimeRichPresenceTray:
    def __init__(self, verbose=False, log_path=None):
        self.verbose = verbose
        self.log_path = log_path or get_log_path()
        self.logger = logging.getLogger(__name__)
        self.icons = load_tray_icons()

        self._lock = threading.Lock()
        self.bridge = None
        self.bridge_thread = None
        self.running = False
        self.status_payload = {
            "connected": False,
            "discord": False,
            "current_activity": None,
        }

        self.icon = pystray.Icon(
            "anime-rich-presence",
            self.icons["dim"],
            "Anime Rich Presence • Starting...",
            menu=self._build_menu(),
        )

    def _status_label(self):
        with self._lock:
            running = self.running
            payload = dict(self.status_payload)
        if not running:
            return "Status: Bridge Stopped"
        if payload.get("discord"):
            return "Status: Live on Discord"
        return "Status: Waiting for Discord"

    def _activity_label(self):
        with self._lock:
            activity = self.status_payload.get("current_activity")
        if not activity:
            return ""
        title = activity.get("details") or ""
        state = activity.get("state") or ""
        if title and state:
            text = f"{title} — {state}"
        else:
            text = title or state
        return (text[:57] + "...") if len(text) > 60 else text

    def _has_activity(self):
        return bool(self._activity_label())

    def _is_running(self):
        with self._lock:
            return self.running

    def _build_menu(self):
        return pystray.Menu(
            pystray.MenuItem(lambda item: self._status_label(), None, enabled=False),
            pystray.MenuItem(
                lambda item: self._activity_label(),
                None,
                enabled=False,
                visible=lambda item: self._has_activity(),
            ),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem(
                lambda item: "Stop Bridge" if self._is_running() else "Start Bridge",
                self._toggle_bridge,
            ),
            pystray.MenuItem(
                "Clear Discord Activity",
                self._clear_activity,
                enabled=lambda item: self._is_running(),
            ),
            pystray.MenuItem("Open Log File", self._open_log),
            pystray.Menu.SEPARATOR,
            pystray.MenuItem("Quit", self._quit),
        )

    def _current_icon_mode(self):
        with self._lock:
            if not self.running:
                return "dim"
            if self.status_payload.get("discord"):
                return "active"
            return "standby"

    def _refresh_icon(self):
        mode = self._current_icon_mode()
        title = f"Anime Rich Presence • {self._status_label().replace('Status: ', '')}"
        try:
            self.icon.icon = self.icons[mode]
            self.icon.title = title
            self.icon.update_menu()
        except Exception:
            pass

    def _on_status_change(self, payload):
        with self._lock:
            self.status_payload = dict(payload)
        self._refresh_icon()

    def start_bridge(self):
        with self._lock:
            if self.running:
                return
            self.running = True
            self.status_payload = {
                "connected": True,
                "discord": False,
                "current_activity": None,
            }

        bridge = EnhancedAnimeRichPresence(
            verbose=self.verbose,
            native_mode=False,
            on_status_change=self._on_status_change,
        )
        with self._lock:
            self.bridge = bridge

        def _runner():
            try:
                bridge.run()
            except Exception as e:
                self.logger.error(f"Bridge server error: {e}")
            finally:
                with self._lock:
                    if self.bridge is bridge:
                        self.bridge = None
                        self.running = False
                        self.status_payload = {
                            "connected": False,
                            "discord": False,
                            "current_activity": None,
                        }
                self._refresh_icon()

        thread = threading.Thread(target=_runner, name="ARPBridgeServer", daemon=True)
        with self._lock:
            self.bridge_thread = thread
        thread.start()
        self._refresh_icon()

    def stop_bridge(self):
        with self._lock:
            bridge = self.bridge
            thread = self.bridge_thread
            self.running = False
            self.status_payload = {
                "connected": False,
                "discord": False,
                "current_activity": None,
            }

        if bridge is not None:
            try:
                bridge.stop_http_server()
            except Exception:
                pass
            if thread is not None and thread.is_alive():
                thread.join(timeout=3.0)
            try:
                bridge.cleanup()
            except Exception:
                pass

        with self._lock:
            if self.bridge is bridge:
                self.bridge = None
                self.bridge_thread = None
        self._refresh_icon()

    def _toggle_bridge(self, _icon=None, _item=None):
        if self._is_running():
            threading.Thread(target=self.stop_bridge, daemon=True).start()
        else:
            threading.Thread(target=self.start_bridge, daemon=True).start()

    def _clear_activity(self, _icon=None, _item=None):
        with self._lock:
            bridge = self.bridge
        if bridge is not None:
            bridge._process_clear()

    def _open_log(self, _icon=None, _item=None):
        try:
            os.makedirs(os.path.dirname(self.log_path), exist_ok=True)
            if not os.path.exists(self.log_path):
                open(self.log_path, "a", encoding="utf-8").close()
            if sys.platform == "darwin":
                subprocess.Popen(["open", self.log_path])
            elif sys.platform == "win32":
                os.startfile(self.log_path)
            else:
                subprocess.Popen(["xdg-open", self.log_path])
        except Exception as e:
            self.logger.warning(f"Could not open log file: {e}")

    def _quit(self, _icon=None, _item=None):
        self.stop_bridge()
        self.icon.stop()

    def run(self):
        self.logger.info("Starting Anime Rich Presence Tray App")

        def _setup(icon):
            icon.visible = True
            self.start_bridge()

        self.icon.run(setup=_setup)


def main():
    parser = argparse.ArgumentParser(description="Anime Rich Presence Tray App")
    parser.add_argument("--verbose", action="store_true", help="Enable verbose logging")
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify tray dependencies, icons, and menu construction without launching UI",
    )
    args = parser.parse_args()

    log_path = get_log_path()
    configure_tray_logging(log_path, verbose=args.verbose)

    app = AnimeRichPresenceTray(verbose=args.verbose, log_path=log_path)
    if args.check:
        assert set(app.icons.keys()) == {"active", "standby", "dim"}
        assert app._build_menu() is not None
        print("Tray check OK (icons loaded, menu constructed)")
        print(f"Log file: {log_path}")
        return 0

    app.run()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
