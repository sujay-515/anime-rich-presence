#!/usr/bin/env python3
"""
Enhanced Anime Rich Presence - Python Desktop App
Single-thread Discord RPC worker, active socket heartbeat, AniList cover caching,
smart rate-limiting, and seamless auto-reconnection.
"""

import argparse
import asyncio
import base64
import hashlib
import json
import logging
import os
import queue
import re
import signal
import struct
import sys
import threading
import time
from datetime import datetime
from urllib.parse import urlparse
from pypresence import Presence
from pypresence.types import ActivityType, StatusDisplayType
import requests

logger = logging.getLogger(__name__)


def configure_logging(native_mode=False):
    """Configure logging safely (never write logs to stdout in native messaging mode)."""
    fmt = '%(asctime)s - %(levelname)s - %(message)s'
    datefmt = '%H:%M:%S'
    handlers = []

    if native_mode:
        if sys.platform == 'darwin':
            log_path = os.path.expanduser('~/Library/Logs/anime-rich-presence.log')
        else:
            log_path = os.path.expanduser('~/.local/state/anime-rich-presence.log')
        try:
            os.makedirs(os.path.dirname(log_path), exist_ok=True)
            handlers.append(logging.FileHandler(log_path, encoding='utf-8'))
        except OSError:
            handlers.append(logging.StreamHandler(sys.stderr))
    else:
        handlers.append(logging.StreamHandler(sys.stderr))

    logging.basicConfig(
        level=logging.INFO,
        format=fmt,
        datefmt=datefmt,
        handlers=handlers,
        force=True
    )


def load_env_file(env_path=".env"):
    """Load key=value pairs from a local .env file into os.environ if present."""
    full_path = os.path.join(os.path.dirname(os.path.abspath(__file__)), env_path)
    if not os.path.exists(full_path):
        return
    try:
        with open(full_path, "r", encoding="utf-8") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                key = key.strip()
                value = value.strip().strip('"').strip("'")
                if key and key not in os.environ:
                    os.environ[key] = value
    except Exception as e:
        logger.warning(f"Could not read .env file: {e}")


load_env_file()


class EnhancedAnimeRichPresence:
    HEARTBEAT_INTERVAL = 3.0
    DISCORD_UPDATE_MIN_INTERVAL = 15.0
    THUMBNAIL_ERROR_TTL = 60.0
    MAX_NATIVE_MESSAGE_BYTES = 1_048_576
    DEFAULT_PORT = 38921
    ALLOWED_ORIGINS = (
        "https://reanime.cz",
        "https://kotoplay.to",
        "https://miruro.tv",
        "https://miruro.to",
        "https://miruro.cx",
        "https://www.miruro.cx",
        "https://gotaku.to",
        "https://animepahe.pw",
    )
    DISCORD_FIELD_URL_MAX_LEN = 256
    DISCORD_BUTTON_URL_MAX_LEN = 512
    DISCORD_BUTTON_LABEL_MAX_LEN = 32
    WATCH_BUTTON_FALLBACK_LABEL = "Watch"
    ANILIST_BUTTON_LABEL = "View on AniList"

    def __init__(self, verbose=False, native_mode=False, native_out=None, on_status_change=None):
        self.client_id = os.environ.get("DISCORD_CLIENT_ID", "1421704557830078464")
        self.host = os.environ.get("HOST", "localhost")
        self.port = int(os.environ.get("PORT", str(self.DEFAULT_PORT)))
        self.verbose = verbose
        self.native_mode = native_mode
        self._native_out = native_out
        self._native_write_lock = threading.Lock()
        self._on_status_change = on_status_change
        self._http_server = None
        self._http_server_lock = threading.Lock()
        self._cleaned_up = False
        self._cleanup_lock = threading.Lock()

        activity_map = {
            "playing": ActivityType.PLAYING,
            "listening": ActivityType.LISTENING,
            "watching": ActivityType.WATCHING,
            "competing": ActivityType.COMPETING,
        }
        status_display_map = {
            "name": StatusDisplayType.NAME,
            "state": StatusDisplayType.STATE,
            "details": StatusDisplayType.DETAILS,
        }
        self.activity_type = activity_map.get(
            os.environ.get("DISCORD_ACTIVITY_TYPE", "watching").strip().lower(),
            ActivityType.WATCHING,
        )
        self.status_display_type = status_display_map.get(
            os.environ.get("DISCORD_STATUS_DISPLAY", "details").strip().lower(),
            StatusDisplayType.DETAILS,
        )
        self.activity_name = os.environ.get("DISCORD_ACTIVITY_NAME", "Anime").strip() or None
        self.use_progress_bar = os.environ.get("DISCORD_PROGRESS_BAR", "true").strip().lower() in ("1", "true", "yes")
        self.use_session_timer = os.environ.get("DISCORD_SESSION_TIMER", "true").strip().lower() in ("1", "true", "yes")
        self.session_start_time = None
        self.last_session_label = None

        self.rpc = None
        self.rpc_loop = None
        self.is_connected = False
        self._waiting_logged = False
        self._stop_event = threading.Event()
        self._state_lock = threading.Lock()
        self._sse_lock = threading.Lock()
        self._sse_clients = set()
        self.rpc_queue = queue.Queue()

        self.current_activity = None
        self.pending_raw_data = None
        self.last_discord_push_time = 0.0
        self.last_discord_raw = None
        self.current_start_time = None

        self.anilist_cache = {}
        self._anilist_error_until = {}
        self.last_logged_state = None

        self.flask_app = None
        if not self.native_mode:
            self.setup_http_server()

        # Start dedicated single-thread Discord RPC worker
        self.rpc_thread = threading.Thread(target=self._rpc_worker, name="DiscordRPCWorker", daemon=True)
        self.rpc_thread.start()

    def _get_pinned_extension_id(self):
        """Derive the pinned Chromium extension ID from env or browser-extension/manifest.json."""
        override = os.environ.get("CHROME_EXTENSION_ID", "").strip().lower()
        if re.fullmatch(r"[a-p]{32}", override):
            return override

        manifest_path = os.path.join(
            os.path.dirname(os.path.abspath(__file__)),
            "browser-extension",
            "manifest.json",
        )
        try:
            with open(manifest_path, "r", encoding="utf-8") as f:
                key = json.load(f).get("key")
            if not key:
                return None
            digest = hashlib.sha256(base64.b64decode(key)).hexdigest()[:32]
            return "".join(chr(ord("a") + int(c, 16)) for c in digest)
        except Exception as e:
            logger.warning(f"Could not derive pinned extension ID from manifest.json: {e}")
            return None

    def setup_http_server(self):
        """Lazily initialize Flask HTTP bridge for --http fallback mode."""
        from flask import Flask, Response, request, jsonify
        from flask_cors import CORS

        self._allowed_origins = set(self.ALLOWED_ORIGINS)
        ext_id = self._get_pinned_extension_id()
        if ext_id:
            self._allowed_origins.add(f"chrome-extension://{ext_id}")

        self.flask_app = Flask(__name__)
        CORS(self.flask_app, origins=sorted(self._allowed_origins))

        @self.flask_app.before_request
        def validate_host_header():
            if not self._is_allowed_host(request.headers.get('Host')):
                logger.warning(f"Rejected request with disallowed Host header: {request.headers.get('Host')}")
                return jsonify({'success': False, 'error': 'Forbidden host'}), 403

        self._register_routes(Response, request, jsonify)

    def _is_allowed_host(self, host_header):
        """Allow only localhost/loopback Host headers to prevent DNS rebinding."""
        if not isinstance(host_header, str) or not host_header.strip():
            return False
        try:
            hostname = urlparse(f"http://{host_header.strip()}").hostname
        except ValueError:
            return False
        if not hostname:
            return False
        allowed_hosts = {"localhost", "127.0.0.1", "::1"}
        if self.host:
            allowed_hosts.add(self.host.strip().lower())
        return hostname.lower() in allowed_hosts

    def _is_allowed_origin(self, origin):
        """Allow requests with no Origin header (local CLI/curl) or from trusted origins."""
        if not origin:
            return True
        normalized = origin.strip().rstrip("/")
        return normalized in self._allowed_origins

    def _get_status_payload(self):
        with self._state_lock:
            return {
                'connected': True,
                'discord': self.is_connected,
                'activity': self.current_activity is not None,
                'current_activity': self.current_activity,
                'timestamp': datetime.now().isoformat()
            }

    def _write_native_message(self, payload):
        """Write a single length-prefixed JSON message to Chrome Native Messaging stdout."""
        if not self._native_out:
            return False
        try:
            encoded = json.dumps(payload).encode('utf-8')
            if len(encoded) > self.MAX_NATIVE_MESSAGE_BYTES:
                logger.warning("Skipping oversized native message (%d bytes)", len(encoded))
                return False
            frame = struct.pack('<I', len(encoded)) + encoded
            with self._native_write_lock:
                self._native_out.write(frame)
                self._native_out.flush()
            return True
        except (BrokenPipeError, OSError, ValueError):
            return False

    def _read_exact(self, stream, size):
        """Read exact byte count from a binary stream, returning None on EOF."""
        chunks = []
        remaining = size
        while remaining > 0:
            chunk = stream.read(remaining)
            if not chunk:
                return None
            chunks.append(chunk)
            remaining -= len(chunk)
        return b''.join(chunks)

    def _read_native_message(self):
        """Read one length-prefixed JSON message from stdin, returning None on EOF."""
        raw_len = self._read_exact(sys.stdin.buffer, 4)
        if raw_len is None:
            return None
        msg_len = struct.unpack('<I', raw_len)[0]
        if msg_len == 0 or msg_len > self.MAX_NATIVE_MESSAGE_BYTES:
            logger.warning("Invalid native message length: %d", msg_len)
            return None
        raw_body = self._read_exact(sys.stdin.buffer, msg_len)
        if raw_body is None:
            return None
        return json.loads(raw_body.decode('utf-8'))

    def _broadcast_status(self):
        status_payload = self._get_status_payload()
        if callable(self._on_status_change):
            try:
                self._on_status_change(status_payload)
            except Exception as e:
                logger.debug(f"Status callback error: {e}")

        if self.native_mode:
            self._write_native_message({'type': 'status', **status_payload})
            return

        payload = json.dumps(status_payload)
        with self._sse_lock:
            clients = list(self._sse_clients)
        for q in clients:
            try:
                if q.full():
                    try:
                        q.get_nowait()
                    except queue.Empty:
                        pass
                q.put_nowait(payload)
            except Exception:
                pass

    def _process_update(self, data):
        """Validate and enqueue an anime activity update (shared by HTTP and native modes)."""
        if not isinstance(data, dict) or not data.get('title'):
            return False, {'success': False, 'error': 'No valid activity data provided'}

        is_diff = self.is_state_different(data, self.last_logged_state)
        if self.verbose or is_diff:
            logger.info(f"RECEIVED DATA: {json.dumps(data, indent=2)}")

        if is_diff:
            self.last_logged_state = data

        with self._state_lock:
            self.pending_raw_data = data
            discord_ready = self.is_connected

        if self._should_push_to_discord(data):
            self.rpc_queue.put(('update', data))

        return True, {
            'success': True,
            'discord': discord_ready,
            'queued': not discord_ready
        }

    def _process_clear(self, done_event=None):
        """Clear tracked activity state and enqueue a Discord RPC clear."""
        with self._state_lock:
            self.pending_raw_data = None
            self.current_activity = None
            self.last_discord_raw = None
            self.current_start_time = None
            self.session_start_time = None
            self.last_session_label = None
            self.last_logged_state = None

        self.rpc_queue.put(('clear', done_event))

    def _register_routes(self, Response, request, jsonify):
        """Setup Flask API routes."""

        @self.flask_app.route('/status', methods=['GET'])
        def get_status():
            return jsonify(self._get_status_payload())

        @self.flask_app.route('/events', methods=['GET'])
        def stream_events():
            client_queue = queue.Queue(maxsize=16)
            with self._sse_lock:
                self._sse_clients.add(client_queue)

            def event_stream():
                try:
                    yield f"data: {json.dumps(self._get_status_payload())}\n\n"
                    while not self._stop_event.is_set():
                        try:
                            msg = client_queue.get(timeout=15.0)
                            if msg is None:
                                break
                            yield f"data: {msg}\n\n"
                        except queue.Empty:
                            yield ": keepalive\n\n"
                finally:
                    with self._sse_lock:
                        self._sse_clients.discard(client_queue)

            return Response(
                event_stream(),
                mimetype='text/event-stream',
                headers={
                    'Cache-Control': 'no-cache',
                    'Connection': 'keep-alive',
                    'X-Accel-Buffering': 'no',
                }
            )

        @self.flask_app.route('/update', methods=['POST'])
        def update_activity():
            if not self._is_allowed_origin(request.headers.get('Origin')):
                logger.warning(f"Rejected /update from disallowed origin: {request.headers.get('Origin')}")
                return jsonify({'success': False, 'error': 'Forbidden origin'}), 403
            try:
                ok, result = self._process_update(request.get_json(silent=True))
                return jsonify(result), (200 if ok else 400)
            except Exception as e:
                logger.error(f"Failed to handle update request: {e}")
                return jsonify({'success': False, 'error': str(e)}), 500

        @self.flask_app.route('/clear', methods=['POST'])
        def clear_activity():
            if not self._is_allowed_origin(request.headers.get('Origin')):
                logger.warning(f"Rejected /clear from disallowed origin: {request.headers.get('Origin')}")
                return jsonify({'success': False, 'error': 'Forbidden origin'}), 403
            try:
                self._process_clear()
                return jsonify({'success': True, 'message': 'Activity cleared'})
            except Exception as e:
                logger.error(f"Failed to handle clear request: {e}")
                return jsonify({'success': False, 'error': str(e)}), 500

    def is_state_different(self, current, last):
        if not last:
            return True
        return (
            current.get('title') != last.get('title') or
            current.get('episode') != last.get('episode') or
            current.get('isPlaying') != last.get('isPlaying') or
            current.get('isPaused') != last.get('isPaused') or
            current.get('privacyMode') != last.get('privacyMode') or
            current.get('showEpisode') != last.get('showEpisode') or
            current.get('showProgress') != last.get('showProgress') or
            current.get('showSiteBadge') != last.get('showSiteBadge') or
            current.get('url') != last.get('url') or
            current.get('sessionStartTime') != last.get('sessionStartTime')
        )

    def _should_push_to_discord(self, data):
        """Push immediately on state changes or seeks; throttle routine playback ticks."""
        if self.last_discord_raw is None:
            return True
        if self.is_state_different(data, self.last_discord_raw):
            return True
        if (data.get('duration') or 0) != (self.last_discord_raw.get('duration') or 0):
            return True

        # Detect user seek by comparing progress delta vs elapsed wall time
        now = time.time()
        elapsed = now - self.last_discord_push_time
        prev_progress = self.last_discord_raw.get('progress') or 0
        curr_progress = data.get('progress') or 0
        is_playing = data.get('isPlaying', True) and not data.get('isPaused', False)

        if is_playing:
            expected_progress = prev_progress + elapsed
            if abs(curr_progress - expected_progress) > 4.0:
                return True
        else:
            if abs(curr_progress - prev_progress) > 2.0:
                return True

        # Push when custom session timer minute label rolls over (when using native bar)
        if self.use_progress_bar and self.use_session_timer and self.session_start_time is not None:
            curr_label = self.format_session_duration(int(now) - self.session_start_time)
            if curr_label != self.last_session_label:
                return True
            return False

        return elapsed >= self.DISCORD_UPDATE_MIN_INTERVAL

    # ------------------------------------------------------------------
    # Dedicated Single-Thread Discord RPC Worker
    # ------------------------------------------------------------------
    def _ensure_worker_loop(self):
        if self.rpc_loop is None or self.rpc_loop.is_closed():
            self.rpc_loop = asyncio.new_event_loop()
            asyncio.set_event_loop(self.rpc_loop)

    def _close_rpc_socket(self):
        if self.rpc:
            try:
                self.rpc.close()
            except Exception:
                pass
            self.rpc = None
        if self.rpc_loop and not self.rpc_loop.is_closed():
            try:
                self.rpc_loop.close()
            except Exception:
                pass
        self.rpc_loop = None

    def _try_connect_discord(self):
        if self.is_connected:
            return True

        self._close_rpc_socket()
        self._ensure_worker_loop()

        try:
            if not self._waiting_logged:
                logger.info("🔗 Connecting to Discord...")
            client = Presence(self.client_id)
            client.connect()
            self.rpc = client
            with self._state_lock:
                self.is_connected = True
            self._waiting_logged = False
            logger.info("✅ Connected to Discord!")
            self._broadcast_status()

            # Restore pending anime if user already has a watch page open
            with self._state_lock:
                pending = self.pending_raw_data
            if pending:
                logger.info("🔄 Syncing active anime to Discord...")
                self._send_discord_update(pending)
            return True
        except Exception as e:
            self._close_rpc_socket()
            with self._state_lock:
                self.is_connected = False
            if not self._waiting_logged:
                logger.info(f"⏳ Waiting for Discord ({e}). Checking every {int(self.HEARTBEAT_INTERVAL)}s...")
                self._waiting_logged = True
            return False

    def _check_discord_alive(self):
        """Check whether the underlying Discord IPC pipe is still open."""
        if not self.is_connected or not self.rpc:
            return False
        try:
            if self.rpc_loop and not self.rpc_loop.is_closed():
                self.rpc_loop.run_until_complete(asyncio.sleep(0.01))
            reader = getattr(self.rpc, 'sock_reader', None)
            writer = getattr(self.rpc, 'sock_writer', None)
            if reader is None or writer is None:
                # Internal socket attributes missing or renamed; assume alive and let rpc.update() detect drops
                return True
            if (callable(getattr(reader, 'at_eof', None)) and reader.at_eof()) or (
                callable(getattr(writer, 'is_closing', None)) and writer.is_closing()
            ):
                raise ConnectionResetError("Discord IPC pipe closed")
            return True
        except Exception as e:
            logger.info(f"🔌 Discord disconnected ({e}). Waiting for reconnect...")
            with self._state_lock:
                self.is_connected = False
            self._waiting_logged = True
            self._close_rpc_socket()
            self._broadcast_status()
            return False

    def _rpc_worker(self):
        """Single thread owning all pypresence calls and asyncio loop."""
        self._ensure_worker_loop()
        self._try_connect_discord()

        while not self._stop_event.is_set():
            try:
                cmd, payload = self.rpc_queue.get(timeout=self.HEARTBEAT_INTERVAL)
            except queue.Empty:
                if self.is_connected:
                    self._check_discord_alive()
                else:
                    self._try_connect_discord()
                continue

            if cmd == 'shutdown':
                break

            # Coalesce queued updates so bursts only send the freshest state
            clear_events = [payload] if (cmd == 'clear' and isinstance(payload, threading.Event)) else []
            if cmd in ('update', 'clear'):
                while True:
                    try:
                        next_cmd, next_payload = self.rpc_queue.get_nowait()
                        if next_cmd == 'shutdown':
                            cmd = 'shutdown'
                            break
                        if next_cmd == 'clear' and isinstance(next_payload, threading.Event):
                            clear_events.append(next_payload)
                        cmd, payload = next_cmd, next_payload
                    except queue.Empty:
                        break
                if cmd == 'shutdown':
                    for ev in clear_events:
                        ev.set()
                    break

            if not self.is_connected:
                self._try_connect_discord()

            if cmd == 'update' and self.is_connected:
                self._send_discord_update(payload)
            elif cmd == 'clear' and self.is_connected:
                self._send_discord_clear()

            for ev in clear_events:
                ev.set()

        self._send_discord_clear()
        self._close_rpc_socket()

    # ------------------------------------------------------------------
    # Formatting & AniList Lookup
    # ------------------------------------------------------------------
    def _sanitize_discord_url(self, url, max_length=DISCORD_FIELD_URL_MAX_LEN):
        """Return a trimmed http(s) URL within Discord's length limit, or None."""
        if not isinstance(url, str):
            return None
        cleaned = url.strip()
        if not cleaned or len(cleaned) > max_length or any(ch.isspace() for ch in cleaned):
            return None
        parsed = urlparse(cleaned)
        if parsed.scheme in ("http", "https") and bool(parsed.netloc):
            return cleaned
        return None

    def _build_watch_button_label(self, site, show_site_badge):
        """Build a Discord button label for the watch link within the 32-char limit."""
        if show_site_badge and isinstance(site, str) and site.strip():
            candidate = f"Watch on {site.strip()}"
            if len(candidate) <= self.DISCORD_BUTTON_LABEL_MAX_LEN:
                return candidate
        return self.WATCH_BUTTON_FALLBACK_LABEL

    def _clean_title_preserving_season(self, title):
        """Strip bracketed tags while keeping season/part/subtitle tokens intact."""
        if not title:
            return ""
        cleaned = re.sub(r'[\(\[\{].*?[\)\]\}]', '', title)
        return ' '.join(cleaned.split()).strip()

    def clean_title_for_search(self, title):
        """Clean anime title to optimize AniList search query matching."""
        if not title:
            return ""
        cleaned = title
        if " - " in cleaned:
            parts = cleaned.split(" - ")
            if len(parts[0]) >= 3:
                cleaned = parts[0]
        if ":" in cleaned:
            parts = cleaned.split(":")
            if len(parts[0]) >= 3:
                cleaned = parts[0]

        cleaned = re.sub(r'\b(Prologue|Epilogue|Special|Movie|OVA|OAD|ONA|Season \d+|Part \d+|Cour \d+)\b.*', '', cleaned, flags=re.IGNORECASE)
        cleaned = re.sub(r'[\(\[\{].*?[\)\]\}]', '', cleaned)
        cleaned = ' '.join(cleaned.split())
        return cleaned.strip()

    def _query_anilist(self, search_title):
        """Query AniList GraphQL API for cover art and site URL."""
        try:
            query = '''
            query ($search: String) {
                Media(search: $search, type: ANIME) {
                    siteUrl
                    coverImage {
                        large
                    }
                }
            }
            '''
            response = requests.post(
                'https://graphql.anilist.co',
                json={'query': query, 'variables': {'search': search_title}},
                timeout=5
            )
            if response.status_code == 200:
                payload = response.json()
                if payload.get('errors'):
                    logger.warning(f"AniList returned GraphQL errors for {search_title}: {payload['errors']}")
                    return ('error', None)

                media = (payload.get('data') or {}).get('Media')
                if not media:
                    return ('not_found', None)

                cover_url = (media.get('coverImage') or {}).get('large')
                site_url = self._sanitize_discord_url(media.get('siteUrl'), max_length=self.DISCORD_BUTTON_URL_MAX_LEN)
                if cover_url or site_url:
                    return ('ok', {'cover': cover_url, 'site_url': site_url})

                return ('not_found', None)

            if response.status_code == 404:
                payload = response.json()
                errors = payload.get('errors') or []
                is_anilist_not_found = (
                    (payload.get('data') or {}).get('Media') is None and
                    any(isinstance(err, dict) and err.get('status') == 404 for err in errors)
                )
                if is_anilist_not_found:
                    return ('not_found', None)

            logger.warning(f"AniList lookup HTTP {response.status_code} for {search_title}")
        except Exception as e:
            logger.warning(f"AniList lookup failed for {search_title}: {e}")

        return ('error', None)

    def get_anime_anilist_info(self, anime_title):
        """Fetch anime cover art and AniList URL with caching and season-preserving fallback."""
        if anime_title in self.anilist_cache:
            return self.anilist_cache[anime_title]

        if time.time() < self._anilist_error_until.get(anime_title, 0):
            return None

        candidates = []
        for candidate in (
            self._clean_title_preserving_season(anime_title),
            self.clean_title_for_search(anime_title),
        ):
            if candidate and candidate not in candidates:
                candidates.append(candidate)

        if not candidates:
            return None

        for candidate in candidates:
            status, info = self._query_anilist(candidate)
            if status == 'ok':
                logger.info(f"📸 Found AniList info for: {anime_title}")
                self.anilist_cache[anime_title] = info
                self._anilist_error_until.pop(anime_title, None)
                return info
            if status == 'error':
                # Transient failure: cool down briefly before retrying instead of poisoning the cache
                self._anilist_error_until[anime_title] = time.time() + self.THUMBNAIL_ERROR_TTL
                return None

        self.anilist_cache[anime_title] = None
        self._anilist_error_until.pop(anime_title, None)
        return None

    def get_anime_thumbnail(self, anime_title):
        """Fetch anime thumbnail from AniList API with caching."""
        info = self.get_anime_anilist_info(anime_title)
        return info.get('cover') if info else None

    def _send_discord_update(self, activity_data):
        if not self.is_connected or not self.rpc or not activity_data:
            return

        try:
            title = activity_data.get('title', 'Unknown Anime')
            is_playing = activity_data.get('isPlaying', True)
            is_paused = activity_data.get('isPaused', False)
            progress = activity_data.get('progress', 0)
            duration = activity_data.get('duration', 0) or 0
            episode = activity_data.get('episode')

            privacy_mode = activity_data.get('privacyMode', False)
            show_episode = activity_data.get('showEpisode', True)
            show_progress = activity_data.get('showProgress', True)
            show_site_badge = activity_data.get('showSiteBadge', True)

            fallback_large_image = "https://i.imgur.com/Obm1W9B.png"
            display_title = "Watching Anime" if privacy_mode else title

            if is_paused or not is_playing:
                small_image = "pause_small"
                small_text = "Paused"
                playing_status = "⏸️ Paused"
            else:
                small_image = "play_small"
                small_text = "Playing"
                playing_status = "▶️ Playing"

            incoming_session_start = activity_data.get('sessionStartTime')
            if isinstance(incoming_session_start, (int, float)) and incoming_session_start > 0:
                self.session_start_time = min(int(incoming_session_start), int(time.time()))
            elif self.session_start_time is None:
                self.session_start_time = int(time.time())

            details_text = display_title if self.activity_type == ActivityType.WATCHING else f"{'⏸️' if (is_paused or not is_playing) else '▶️'} {display_title}"

            discord_activity = {
                'activity_type': self.activity_type,
                'status_display_type': StatusDisplayType.NAME if privacy_mode else self.status_display_type,
                'name': self.activity_name,
                'details': details_text,
                'state': self.format_episode_state(
                    activity_data,
                    is_paused or not is_playing,
                    show_episode=show_episode,
                    show_progress=show_progress,
                    show_site_badge=show_site_badge,
                    privacy_mode=privacy_mode
                ),
                'large_image': fallback_large_image,
                'large_text': display_title,
                'small_image': small_image,
                'small_text': small_text,
            }

            if self.use_progress_bar and not privacy_mode and show_progress and is_playing and not is_paused and progress is not None and duration > 0:
                calculated_start = int(time.time() - progress)
                if (self.current_start_time is None or
                    abs(self.current_start_time - calculated_start) > 3 or
                    self.last_discord_raw is None or
                    self.last_discord_raw.get('title') != title or
                    self.last_discord_raw.get('episode') != episode):
                    self.current_start_time = calculated_start
                discord_activity['start'] = self.current_start_time
                discord_activity['end'] = self.current_start_time + int(duration)
            else:
                self.current_start_time = None
                # Keep persistent session timestamp when paused so Discord's timer never resets to 0:00
                discord_activity['start'] = self.session_start_time

            if not privacy_mode:
                anilist_info = self.get_anime_anilist_info(title)
                thumbnail_url = activity_data.get('coverArt') or (anilist_info.get('cover') if anilist_info else None)
                if thumbnail_url:
                    discord_activity['large_image'] = thumbnail_url
                    discord_activity['large_text'] = title

                watch_url_field = self._sanitize_discord_url(
                    activity_data.get('url'),
                    max_length=self.DISCORD_FIELD_URL_MAX_LEN
                )
                watch_url_btn = self._sanitize_discord_url(
                    activity_data.get('url'),
                    max_length=self.DISCORD_BUTTON_URL_MAX_LEN
                )
                anilist_raw_url = anilist_info.get('site_url') if anilist_info else None
                anilist_url_field = self._sanitize_discord_url(
                    anilist_raw_url,
                    max_length=self.DISCORD_FIELD_URL_MAX_LEN
                )
                anilist_url_btn = self._sanitize_discord_url(
                    anilist_raw_url,
                    max_length=self.DISCORD_BUTTON_URL_MAX_LEN
                )

                discord_activity['details_url'] = watch_url_field or anilist_url_field
                discord_activity['state_url'] = watch_url_field
                discord_activity['large_url'] = anilist_url_field or watch_url_field

                buttons = []
                if watch_url_btn:
                    buttons.append({
                        'label': self._build_watch_button_label(activity_data.get('site'), show_site_badge),
                        'url': watch_url_btn
                    })
                if anilist_url_btn:
                    buttons.append({
                        'label': self.ANILIST_BUTTON_LABEL,
                        'url': anilist_url_btn
                    })
                if buttons:
                    discord_activity['buttons'] = buttons

            # Abort if /clear was called while waiting on AniList network lookup
            with self._state_lock:
                if self.pending_raw_data is None:
                    return

            discord_activity = {k: v for k, v in discord_activity.items() if v is not None}

            self.rpc.update(**discord_activity)

            state_changed = self.is_state_different(activity_data, self.last_discord_raw)
            with self._state_lock:
                self.current_activity = discord_activity
                self.last_discord_raw = activity_data
                self.last_discord_push_time = time.time()
                if self.session_start_time is not None:
                    self.last_session_label = self.format_session_duration(int(time.time()) - self.session_start_time)

            if self.verbose or state_changed:
                logger.info(f"📺 Updated Discord activity: {title} - {playing_status}")
            self._broadcast_status()

        except Exception as e:
            logger.warning(f"🔌 Discord update failed ({e}). Reconnecting...")
            with self._state_lock:
                self.is_connected = False
            self._waiting_logged = True
            self._close_rpc_socket()
            self._broadcast_status()

    def _send_discord_clear(self):
        with self._state_lock:
            self.current_activity = None
            self.last_discord_raw = None
            self.current_start_time = None
        if not self.is_connected or not self.rpc:
            return
        try:
            self.rpc.clear()
            logger.info("🧹 Cleared Discord activity")
            self._broadcast_status()
        except Exception as e:
            logger.warning(f"🔌 Discord clear failed ({e}). Marking disconnected...")
            with self._state_lock:
                self.is_connected = False
            self._waiting_logged = True
            self._close_rpc_socket()
            self._broadcast_status()

    def format_session_duration(self, seconds):
        if not seconds or seconds < 60:
            return "<1m"
        total_mins = int(seconds // 60)
        hours, mins = divmod(total_mins, 60)
        if hours > 0:
            return f"{hours}h {mins}m"
        return f"{mins}m"

    def format_episode_state(self, activity_data, is_paused_state, show_episode=True, show_progress=True, show_site_badge=True, privacy_mode=False):
        parts = []
        if is_paused_state:
            parts.append("Paused")

        if show_episode and activity_data.get('episode') is not None and not privacy_mode:
            parts.append(f"Episode {activity_data['episode']}")

        # Show text progress fallback when paused, using persistent timer, or when duration isn't available yet
        has_native_bar = self.use_progress_bar and show_progress and (not is_paused_state) and bool(activity_data.get('duration'))
        if show_progress and not has_native_bar and activity_data.get('progress') is not None and activity_data.get('duration') and not privacy_mode:
            progress_time = self.format_time(activity_data['progress'])
            duration_time = self.format_time(activity_data['duration'])
            progress_percent = min(100, max(0, int((activity_data['progress'] / activity_data['duration']) * 100)))
            parts.append(f"{progress_time} / {duration_time} ({progress_percent}%)")

        if show_site_badge:
            site = activity_data.get('site', 'Miruro') if not privacy_mode else 'Anime'
            parts.append(site)

        # Show custom watch-session timer in state while native progress bar occupies timestamps
        if self.use_session_timer and has_native_bar and not privacy_mode and self.session_start_time is not None:
            session_label = self.format_session_duration(int(time.time()) - self.session_start_time)
            parts.append(f"⏱ {session_label}")

        return " • ".join(parts) if parts else "Watching"

    def format_time(self, seconds):
        if not seconds or seconds < 0:
            return "0:00"
        mins = int(seconds // 60)
        secs = int(seconds % 60)
        return f"{mins}:{secs:02d}"

    def run(self):
        from werkzeug.serving import make_server

        if not self.verbose:
            logging.getLogger('werkzeug').setLevel(logging.WARNING)

        logger.info(f"🚀 Starting Enhanced Anime Rich Presence server on http://{self.host}:{self.port}")
        if self.port != self.DEFAULT_PORT:
            logger.warning(
                f"PORT={self.port} differs from default {self.DEFAULT_PORT}. "
                f"The browser extension connects to localhost:{self.DEFAULT_PORT} unless DEFAULT_HTTP_PORT in browser-extension/background.js is also updated."
            )
        logger.info(f"🔌 Caching: Enabled. Verbose logs: {'Enabled' if self.verbose else 'Disabled (State changes only)'}")

        server = make_server(self.host, self.port, self.flask_app, threaded=True)
        with self._http_server_lock:
            self._http_server = server

        try:
            server.serve_forever()
        except KeyboardInterrupt:
            logger.info("\n🛑 Shutting down...")
        finally:
            with self._http_server_lock:
                self._http_server = None
            try:
                server.server_close()
            except Exception:
                pass
            self.cleanup()

    def stop_http_server(self):
        """Gracefully stop the running HTTP server from another thread or signal handler."""
        self._stop_event.set()
        with self._http_server_lock:
            server = self._http_server
        if server is not None:
            try:
                server.shutdown()
            except Exception:
                pass
            try:
                server.server_close()
            except Exception:
                pass

    def run_native(self):
        """Run as a Chrome/Brave Native Messaging host over stdin/stdout."""
        logger.info("🚀 Starting Anime Rich Presence in Native Messaging mode")
        self._broadcast_status()

        try:
            while not self._stop_event.is_set():
                try:
                    msg = self._read_native_message()
                except Exception as e:
                    logger.warning(f"Failed to decode native message: {e}")
                    break

                if msg is None:
                    break

                if not isinstance(msg, dict):
                    continue

                msg_type = msg.get('type')
                req_id = msg.get('reqId')

                if msg_type == 'update':
                    ok, result = self._process_update(msg.get('data'))
                    reply = {'type': 'ack', **result}
                    if req_id is not None:
                        reply['reqId'] = req_id
                    if not ok:
                        reply['success'] = False
                    self._write_native_message(reply)
                elif msg_type == 'clear':
                    done_event = threading.Event()
                    self._process_clear(done_event=done_event)
                    done_event.wait(timeout=2.0)
                    reply = {'type': 'cleared', 'success': True}
                    if req_id is not None:
                        reply['reqId'] = req_id
                    self._write_native_message(reply)
                elif msg_type in ('status', 'ping'):
                    reply = {'type': 'status', **self._get_status_payload()}
                    if req_id is not None:
                        reply['reqId'] = req_id
                    self._write_native_message(reply)
        except KeyboardInterrupt:
            pass
        finally:
            self.cleanup()

    def cleanup(self):
        with self._cleanup_lock:
            if self._cleaned_up:
                return
            self._cleaned_up = True

        self._stop_event.set()
        with self._sse_lock:
            for q in self._sse_clients:
                try:
                    q.put_nowait(None)
                except Exception:
                    pass
        self.rpc_queue.put(('shutdown', None))
        if self.rpc_thread.is_alive():
            self.rpc_thread.join(timeout=2.0)
        logger.info("👋 Goodbye!")


def main():
    parser = argparse.ArgumentParser(description="Enhanced Anime Rich Presence")
    parser.add_argument('--verbose', action='store_true', help='Enable verbose progress logging')
    mode_group = parser.add_mutually_exclusive_group()
    mode_group.add_argument('--native', action='store_true', help='Run as a Chromium Native Messaging host (stdin/stdout)')
    mode_group.add_argument('--http', action='store_true', help='Run as a local Flask HTTP bridge (default)')
    args = parser.parse_args()

    if args.native:
        native_out = sys.stdout.buffer
        sys.stdout = sys.stderr
        configure_logging(native_mode=True)
        app = EnhancedAnimeRichPresence(verbose=args.verbose, native_mode=True, native_out=native_out)
        try:
            app.run_native()
        except Exception as e:
            logger.error(f"Fatal native host error: {e}")
            return 1
        return 0

    configure_logging(native_mode=False)

    print("🎌 Enhanced Anime Rich Presence")
    print("=" * 50)
    print("Features:")
    print("• Persistent green timestamp")
    print("• Progress time display")
    print("• Dynamic anime thumbnails from AniList (cached)")
    print("• Multi-site support: Re:Anime, KotoPlay, Miruro, Gotaku & AnimePahe")
    print("• Thread-safe Discord RPC worker with active heartbeat")
    print("=" * 50)

    app = EnhancedAnimeRichPresence(verbose=args.verbose)
    if threading.current_thread() is threading.main_thread():
        def _handle_sigterm(_signum, _frame):
            logger.info("🛑 Received SIGTERM, shutting down...")
            threading.Thread(target=app.stop_http_server, daemon=True).start()

        signal.signal(signal.SIGTERM, _handle_sigterm)

    try:
        app.run()
    except Exception as e:
        logger.error(f"Fatal server error: {e}")
        return 1
    return 0


if __name__ == "__main__":
    exit(main())
