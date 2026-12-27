# 🎌 Anime Rich Presence for Discord

> **Note:** Just a fun project I worked on! Still a work in progress in places as streaming sites change, feel free to explore or tinker with it.

Show what anime you're watching in real-time on Discord with native **Watching** status, live episode progress bars, dynamic cover art, and a frosted-glass browser extension.

### Supported Sites
- **Re:Anime** (`reanime.cz`)
- **KotoPlay** (`kotoplay.to`)
- **Miruro** (`miruro.cx`, `miruro.to`, `miruro.tv`)
- **Gotaku** (`gotaku.to`)
- **AnimePahe** (`animepahe.pw` and mirrors — *availability depends on mirror/Cloudflare access*)

---

## 📸 Preview

| Browser Extension | Discord Activity *(Playing & Paused)* |
| :---: | :---: |
| <img src="screenshots/popup.png" width="260" alt="Extension Popup" /> | <img src="screenshots/discord_playing.png" width="440" alt="Discord Playing Activity" /><br><br><img src="screenshots/discord_paused.png" width="440" alt="Discord Paused Activity" /> |

---

## ✨ Features

- **👀 Native Watching Status & Live Progress Bar**: Displays `Watching Anime` with Discord's native live progress bar while playing, a custom watch-session counter (`⏱ 14m`) in the status line, and a persistent session timer when paused.
- **💡 Dynamic Toolbar Icon**: Extension icon glows bright when connected to Discord, shifts to amber when waiting for Discord, and dims when the desktop app is offline—updated in real time over SSE (`/events`), no click needed.
- **🪟 Frosted Glass Extension UI**: Neutral translucent popup that samples a subtle accent tint from the anime you're watching, with toggles for:
  - **Privacy Mode**: Hides anime title, episode, cover art, and progress on Discord.
  - **Show Episode Number**, **Show Playback Progress**, and **Show Streaming Site**.
- **🖼️ AniList Cover Art + Caching**: Uses site artwork when available or fetches covers from AniList GraphQL with local caching.
- **⚡ Lightweight & Resilient**: Only injects into supported anime tabs (including cross-origin player iframes), persists state across MV3 service worker sleeps, and runs Discord RPC on a dedicated thread with a 3s reconnect heartbeat.

---

## 🚀 Quick Setup

### 1. Discord Application Setup *(Optional)*

The app works out of the box using the default client ID and `ActivityType.WATCHING` (`Watching Anime`). If you want to customize it with your own Discord app:

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) and click **New Application**.
2. Name your application (e.g., **Anime**).
3. Copy the **Application ID**, duplicate `.env.example` as `.env`, and set `DISCORD_CLIENT_ID=<your-id>`.

![Discord Status Example](screenshots/app_name.png)

---

### 2. Set Up the Desktop Backend

Requires Python 3.8+:

```bash
# 1. Clone repository
git clone https://github.com/sujay-515/anime-rich-presence.git
cd anime-rich-presence

# 2. (Optional) Configure environment variables
cp .env.example .env

# 3. Create virtual environment & install dependencies
python3 -m venv venv
source venv/bin/activate
pip install -r requirements.txt
```

### Choose Your Launch Mode

Run `./setup.sh` on macOS/Linux for a quick interactive picker, or run one of the scripts below directly:

| Mode | Best For | Background Process | Command |
| :--- | :--- | :--- | :--- |
| **1. Native Messaging** | Brave / Chrome / Arc / Edge — zero terminal | Only while an anime tab or popup is open | `./install_native_host.sh` |
| **2. Menu Bar / Tray App** | Clickable icon to start, stop, clear & view logs | While tray app is running | `./run_tray.sh` / `run_tray.bat` |
| **3. Autostart Service** | Set-and-forget background HTTP bridge | At login (or only while Discord is open) | `./install_autostart.sh` / `install_autostart.bat` |
| **4. Manual HTTP Fallback** | Terminal debugging & `curl` testing | Only while terminal is open | `./run.sh` / `run.bat` |

> **Note:** Pick **one** automatic mode at a time. Don't run Native Messaging and HTTP autostart simultaneously, or two bridges can compete for Discord Rich Presence.

#### Option 1: Native Messaging *(Recommended — Starts Only on Anime Tabs)*
Register the native host once so Brave / Chrome / Arc / Edge launches the Python helper automatically **only** when you open a supported anime tab (or the extension popup), and shuts it down 5 seconds after going idle:

```bash
# Auto-detect installed Chromium browsers (or pass --browser brave / chrome / all)
./install_native_host.sh
```

- On macOS, `--browser brave` installs into both Brave's and Chrome's `NativeMessagingHosts` folders (Brave Core reads Chrome's path on macOS).
- Logs are written to `~/Library/Logs/anime-rich-presence.log` (macOS) or `~/.local/state/anime-rich-presence.log` (Linux).
- To uninstall later: `./install_native_host.sh --uninstall`.

#### Option 2: Menu Bar / System Tray App
Install the optional tray dependencies (`pystray` + `Pillow`), then launch the tray app for one-click **Start / Stop**, **Clear Discord Activity**, and **Open Log File**:

```bash
pip install -r requirements-tray.txt

# macOS / Linux
./run_tray.sh

# Windows (windowless)
run_tray.bat
```

- Logs are written to `~/Library/Logs/anime-rich-presence-tray.log` (macOS), `~/.local/state/anime-rich-presence-tray.log` (Linux), or `%LOCALAPPDATA%\AnimeRichPresence\tray.log` (Windows).

#### Option 3: Autostart Background Service
Run the HTTP bridge silently in the background with no terminal window:

**macOS (`launchd`):**
```bash
# Start automatically on login (keeps running silently at ~0% CPU when idle)
./install_autostart.sh

# Or only run Python while Discord is open (checks every 15s)
./install_autostart.sh --discord-only

# Or launch the menu bar / tray app at login (requires requirements-tray.txt)
./install_autostart.sh --tray

# Uninstall later
./install_autostart.sh --uninstall
```

- Logs are written to `~/Library/Logs/anime-rich-presence-http.log`.

**Windows (Startup folder):**
```bat
REM Launch HTTP bridge silently at Windows login
install_autostart.bat

REM Or launch the system tray app silently at Windows login
install_autostart.bat --tray

REM Uninstall later
install_autostart.bat --uninstall
```

#### Option 4: Manual HTTP Fallback
If you prefer not to install a native host or autostart agent (or want to debug with `curl`), the extension automatically falls back to the local HTTP bridge:

```bash
# macOS / Linux
./run.sh

# Windows
run.bat
```

*(You can also run `./start_with_retry.sh` to auto-restart if the process stops, or pass `--verbose` to log every tick.)*

#### Optional `.env` Settings

| Variable | Default | Description |
| :--- | :--- | :--- |
| `DISCORD_CLIENT_ID` | Built-in ID | Custom Discord Application ID |
| `DISCORD_ACTIVITY_TYPE` | `watching` | `watching`, `playing`, `listening`, or `competing` |
| `DISCORD_ACTIVITY_NAME` | `Anime` | Label shown after `Watching ` |
| `DISCORD_STATUS_DISPLAY` | `details` | `details` (anime title), `state`, or `name` |
| `DISCORD_PROGRESS_BAR` | `true` | Native progress bar while playing (`false` uses green `📺` timer) |
| `DISCORD_SESSION_TIMER` | `true` | Shows `⏱ Xm` watch duration alongside the progress bar |
| `HOST` / `PORT` | `localhost` / `3000` | Local Flask bridge address |

---

### 3. Install the Browser Extension

1. Open your Chromium browser (Chrome, Brave, Edge, Opera).
2. Navigate to `chrome://extensions/`.
3. Enable **Developer mode** (top-right toggle).
4. Click **Load unpacked** and select the [`browser-extension`](./browser-extension) folder from this repository.
5. Pin the extension to your toolbar to see the live glowing/dimmed connection icon.

---

### 4. Start Watching!

1. Make sure the Discord desktop app is running.
2. Open any anime on **Re:Anime**, **KotoPlay**, **Miruro**, **Gotaku**, or **AnimePahe**.
3. Play an episode—your Discord status and extension popup will sync automatically.

---

## 🛠️ Architecture

```
┌──────────────────────────────────────┐
│          Browser Extension           │
│  (On-demand top & iframe detection)  │
└──────────────────┬───────────────────┘
                   │ POST /update (JSON)
                   ▼
┌──────────────────────────────────────┐
│         Python Backend App           │
│     (Flask Bridge on Port 3000)      │
└──────────────────┬───────────────────┘
                   │ Single-Thread RPC Worker
                   ▼
┌──────────────────────────────────────┐
│         Discord Desktop App          │
│       (Native Watching Status)       │
└──────────────────────────────────────┘
```

---

## 📄 License

[MIT License](./LICENSE). Feel free to use, modify, and distribute.
