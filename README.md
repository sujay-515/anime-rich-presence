# 🎌 Anime Rich Presence for Discord

> **Note:** Just a fun project I worked on! Still a work in progress in places as streaming sites change, feel free to explore or tinker with it.
>
> **Browser support:** Currently targets **Chromium browsers** (Chrome, Brave, Arc, Edge, Opera).

Show what anime you're watching in real-time on Discord with native **Watching** status, live episode progress bars, dynamic cover art, clickable **Watch / AniList** links, and a frosted-glass browser extension.

### Supported Sites
- **Re:Anime** (`reanime.cz`)
- **KotoPlay** (`kotoplay.to`)
- **Miruro** (`miruro.cx`, `miruro.to`, `miruro.tv`)
- **Gotaku** (`gotaku.to`)
- **AnimePahe** (`animepahe.pw` and mirrors — *availability depends on mirror/Cloudflare access*)

---

## 📸 Preview

| Browser Extension | Discord Activity *(Playing & Paused — as seen by others)* |
| :---: | :---: |
| <img src="screenshots/popup.png" width="260" alt="Extension Popup" /> | <img src="screenshots/discord_playing.png" width="440" alt="Discord Playing Activity" /><br><br><img src="screenshots/discord_paused.png" width="440" alt="Discord Paused Activity" /> |

<sub>*Note: Discord only displays the **Watch** and **AniList** buttons to other users viewing your profile (your own profile view hides them).*</sub>

---

## ✨ Features

- **👀 Native Watching Status & Live Progress**: Shows `Watching Anime` with Discord's live progress bar while playing, a watch-session counter (`⏱ 14m`), and a persistent timer when paused.
- **🔗 Clickable Watch & AniList Links**: Title, episode line, cover art, and buttons link directly to the active episode and its AniList entry (omitted in Privacy Mode).
- **🎬 Smooth Episode Transitions**: Holds presence steady across episode switches and page refreshes without flashing `Paused` or offline, and preserves your watch-session timer across refreshes.
- **💡 Dynamic Toolbar Icon & Frosted Popup**: Toolbar icon shifts between active, amber, and dimmed *(live while an anime tab is open in Native Messaging mode, or continuously in Tray/HTTP mode)*. Popup samples an accent tint from the anime with toggles for **Privacy Mode**, episode number, progress, and site badge.
- **🖼️ Cached AniList Cover Art**: Uses site artwork when available or fetches covers and links from AniList GraphQL with local caching.
- **⚡ Lightweight & Resilient**: Only injects into supported anime tabs (including cross-origin iframes), stays connected across browser idle, and runs Discord RPC on a dedicated thread with a 3s heartbeat.

---

## 🚀 Quick Setup

Requires **Python 3.8+** and a **Chromium browser** (Chrome, Brave, Arc, Edge, or Opera).

### 1. Clone & run setup
```bash
git clone https://github.com/sujay-515/anime-rich-presence.git
cd anime-rich-presence
./setup.sh
```
On macOS/Linux, `./setup.sh` creates the Python virtual environment, installs dependencies, and lets you pick a launch mode (**Native Messaging** is recommended—zero terminal, starts only while an anime tab is open).

*(On Windows, create a venv, run `pip install -r requirements.txt`, then launch `install_autostart.bat`, `run_tray.bat`, or `run.bat`.)*

### 2. Load the browser extension
1. Open `chrome://extensions/` and enable **Developer mode** (top-right).
2. Click **Load unpacked** and select the [`browser-extension`](./browser-extension) folder.
3. Pin the extension to your toolbar to see the live glowing/dimmed status icon.

### 3. Watch anime
Make sure Discord desktop is open, then open an episode on **Re:Anime**, **KotoPlay**, **Miruro**, **Gotaku**, or **AnimePahe**. Your Discord status and popup will sync automatically.

---

## 🛠️ Architecture

```
┌──────────────────────────────────────┐
│          Browser Extension           │
│  (On-demand top & iframe detection)  │
└──────────┬──────────────────┬────────┘
           │                  │
    Primary (Native)    Fallback (HTTP)
     stdin / stdout     localhost:38921
   (on-demand, no port)       │
           │                  │
           ▼                  ▼
┌──────────────────────────────────────┐
│         Python Backend App           │
│ (Native Messaging / Flask Bridge)    │
└──────────────────┬───────────────────┘
                   │ Single-Thread RPC Worker
                   ▼
┌──────────────────────────────────────┐
│         Discord Desktop App          │
│       (Native Watching Status)       │
└──────────────────────────────────────┘
```

---

## ⚙️ Advanced & Customization

### Launch Modes

| Mode | Best For | Background Process | Command |
| :--- | :--- | :--- | :--- |
| **1. Native Messaging** *(macOS/Linux)* | Brave / Chrome / Arc / Edge — zero terminal | Only while an anime tab or popup is open | `./install_native_host.sh` |
| **2. Menu Bar / Tray App** | Clickable icon to start, stop, clear & view logs | While tray app is running | `./run_tray.sh` / `run_tray.bat` |
| **3. Autostart Service** | Set-and-forget background HTTP bridge | At login (or only while Discord is open) | `./install_autostart.sh` / `install_autostart.bat` |
| **4. Manual HTTP Fallback** | Terminal debugging & `curl` testing | Only while terminal is open | `./run.sh` / `run.bat` |

> **Note:** Pick **one** automatic mode at a time. Don't run Native Messaging and HTTP autostart simultaneously, or two bridges can compete for Discord Rich Presence.

#### Option 1: Native Messaging *(Recommended — macOS/Linux)*
Currently macOS/Linux only (Windows users can pick Option 2, 3, or 4 below).
```bash
# Auto-detect installed Chromium browsers (or pass --browser brave / chrome / all)
./install_native_host.sh
```
- On macOS, `--browser brave` installs into both Brave's and Chrome's `NativeMessagingHosts` folders (Brave Core reads Chrome's path on macOS).
- Logs: `~/Library/Logs/anime-rich-presence.log` (macOS) or `~/.local/state/anime-rich-presence.log` (Linux).
- Uninstall: `./install_native_host.sh --uninstall`.

#### Option 2: Menu Bar / System Tray App
```bash
pip install -r requirements-tray.txt
./run_tray.sh   # macOS / Linux
run_tray.bat    # Windows (windowless)
```
- Logs: `~/Library/Logs/anime-rich-presence-tray.log` (macOS), `~/.local/state/anime-rich-presence-tray.log` (Linux), or `%LOCALAPPDATA%\AnimeRichPresence\tray.log` (Windows).

#### Option 3: Autostart Background Service
**macOS (`launchd`):**
```bash
./install_autostart.sh                # Start automatically on login
./install_autostart.sh --discord-only # Only run Python while Discord is open
./install_autostart.sh --tray         # Launch the menu bar app at login
./install_autostart.sh --uninstall    # Remove LaunchAgent
```
- Logs: `~/Library/Logs/anime-rich-presence-http.log`.

**Windows (Startup folder):**
```bat
install_autostart.bat             REM HTTP bridge at login
install_autostart.bat --tray      REM System tray app at login
install_autostart.bat --uninstall REM Remove startup entry
```

#### Option 4: Manual HTTP Fallback
```bash
./run.sh        # macOS / Linux
run.bat         # Windows
```
*(You can also run `./start_with_retry.sh` to auto-restart if the process stops, or pass `--verbose` to log every tick.)*

---

### Custom Discord Application *(Optional)*

The app works out of the box using the built-in default client ID and `ActivityType.WATCHING` (`Watching Anime`). If you want to customize it with your own Discord app:

1. Go to the [Discord Developer Portal](https://discord.com/developers/applications) and click **New Application**.
2. Name your application (e.g., **Anime**).
3. Copy the **Application ID**, run `cp .env.example .env`, and set `DISCORD_CLIENT_ID=<your-id>`.

![Discord Status Example](screenshots/app_name.png)

### Optional `.env` Settings

| Variable | Default | Description |
| :--- | :--- | :--- |
| `DISCORD_CLIENT_ID` | Built-in ID | Custom Discord Application ID |
| `DISCORD_ACTIVITY_TYPE` | `watching` | `watching`, `playing`, `listening`, or `competing` |
| `DISCORD_ACTIVITY_NAME` | `Anime` | Label shown after `Watching ` |
| `DISCORD_STATUS_DISPLAY` | `details` | `details` (anime title), `state`, or `name` |
| `DISCORD_PROGRESS_BAR` | `true` | Native progress bar while playing (`false` uses green `📺` timer) |
| `DISCORD_SESSION_TIMER` | `true` | Shows `⏱ Xm` watch duration alongside the progress bar |

---

## 🩺 Troubleshooting

- **Status isn't showing up in Discord:** Make sure the **Discord desktop app** is running (Discord in a browser tab doesn't support local Rich Presence).
- **Still blank even with Discord open:** Check **Settings → Activity Privacy → Share your detected activity with others** is turned on in Discord.
- **Linux (Flatpak / Snap Discord):** Sandboxed Discord installs can block the local IPC socket. Use a native package (`.deb` / `.rpm` / Arch) or expose the IPC socket to the sandbox.
- **Can't see the Watch / AniList buttons:** Discord only displays Rich Presence buttons to *other* users viewing your profile—your own profile view hides them.

---

## 📄 License

[MIT License](./LICENSE). Feel free to use, modify, and distribute.
