// background.js - MV3-safe state manager & Discord bridge

const SUPPORTED_SITE_REGEX = /(?:^|\.)(?:miruro|reanime|kotoplay|gotaku|animepahe)\./i;
const NATIVE_HOST_NAME = 'com.anime_rich_presence.host';
const NATIVE_IDLE_DISCONNECT_MS = 5000;
const NATIVE_CLEAR_TIMEOUT_MS = 2000;
const NATIVE_RETRY_COOLDOWN_MS = 10000;
const DEFAULT_HTTP_PORT = 38921;
const CLEAR_GRACE_MS = 10000;
const TRANSITION_PAUSE_GRACE_MS = 8000;
const METADATA_WAIT_MS = 3000;
const PAUSE_DEBOUNCE_MS = 1500;
const SESSION_RESUME_WINDOW_MS = 60000;

function isPlaybackActive(playback) {
    return Boolean(playback && playback.isPlaying && !playback.isPaused && !playback.ended);
}

function isSupportedAnimeUrl(url) {
    if (!url || !/^https?:\/\//i.test(url)) return false;
    try {
        const hostname = new URL(url).hostname;
        return SUPPORTED_SITE_REGEX.test(hostname);
    } catch (e) {
        return false;
    }
}

class BackgroundService {
    constructor() {
        this.serverUrl = `http://localhost:${DEFAULT_HTTP_PORT}`;
        this.memoryState = {
            tabStates: {},
            currentActivity: null,
            lastServerOk: false,
            lastDiscordOk: false,
            sessionStartTime: null,
            sessionEndedAt: null
        };
        this.tabTimers = new Map();
        this.lastIconKey = null;
        this.stateQueue = Promise.resolve();
        this.sseActive = false;
        this.sseRetryMs = 2000;
        this.sseRetryTimer = null;
        this.nativePort = null;
        this.nativePending = new Map();
        this.nativeReqCounter = 0;
        this.idleDisconnectTimer = null;
        this.nativeRetryAfter = 0;
        this.nativeInstalled = null;
        this.lastNativeError = '';
        this.init();
    }

    init() {
        console.log('Anime Rich Presence: Background service worker started');

        chrome.runtime.onMessage.addListener((message, sender, sendResponse) => {
            this.handleMessage(message, sender)
                .then(res => sendResponse(res))
                .catch(err => sendResponse({ success: false, error: err.message }));
            return true;
        });

        chrome.tabs.onRemoved.addListener((tabId) => {
            const key = String(tabId);
            this.enqueue(async () => {
                this.clearTabTimer(key);
                const store = await this.loadState();
                if (store.tabStates[key]) {
                    delete store.tabStates[key];
                    await this.saveState(store);
                    await this.syncBestTab(store);
                }
            });
        });

        chrome.tabs.onUpdated.addListener((tabId, changeInfo, tab) => {
            if (changeInfo.url) {
                if (!isSupportedAnimeUrl(changeInfo.url)) {
                    const key = String(tabId);
                    this.enqueue(async () => {
                        this.clearTabTimer(key);
                        const store = await this.loadState();
                        if (store.tabStates[key]) {
                            delete store.tabStates[key];
                            await this.saveState(store);
                            await this.syncBestTab(store);
                        }
                    });
                }
            }
            if (changeInfo.status === 'complete' && tab && isSupportedAnimeUrl(tab.url)) {
                this.injectIfSupported(tabId);
            }
        });

        // Inject into main frame and dynamically spawned player iframes ONLY on supported anime tabs
        if (chrome.webNavigation) {
            const onNav = (details) => {
                if (!details || details.tabId < 0) return;
                if (details.url && (details.url === 'about:blank' || details.url.startsWith('chrome'))) return;
                this.injectIfSupported(details.tabId, details.frameId);
            };
            chrome.webNavigation.onCompleted.addListener(onNav);
            if (chrome.webNavigation.onHistoryStateUpdated) {
                chrome.webNavigation.onHistoryStateUpdated.addListener(onNav);
            }
        }

        chrome.tabs.onActivated.addListener(() => {
            this.enqueue(async () => {
                const store = await this.loadState();
                if (Object.keys(store.tabStates).length > 0) {
                    await this.syncBestTab(store);
                }
            });
        });

        chrome.storage.onChanged.addListener((changes, areaName) => {
            if (areaName === 'local') {
                const keys = ['privacyMode', 'showEpisode', 'showProgress', 'showSiteBadge'];
                if (keys.some(k => k in changes)) {
                    this.enqueue(async () => {
                        const store = await this.loadState();
                        if (Object.keys(store.tabStates).length > 0) {
                            await this.syncBestTab(store);
                        }
                    });
                }
            }
        });

        if (chrome.alarms) {
            chrome.alarms.create('healthCheck', { periodInMinutes: 0.5 });
            chrome.alarms.onAlarm.addListener((alarm) => {
                if (alarm.name === 'healthCheck') {
                    this.enqueue(() => this.checkAndResyncIfNeeded());
                }
            });
        }

        if (chrome.runtime.onStartup) {
            chrome.runtime.onStartup.addListener(() => {
                this.enqueue(async () => {
                    await this.loadNativeHint();
                    await this.getStatus(true, false);
                });
            });
        }

        // Update toolbar icon state on service worker wake (Option A: do not spawn native host while idle)
        this.enqueue(async () => {
            await this.loadNativeHint();
            await this.getStatus(true, false);
        });

        chrome.runtime.onInstalled.addListener(async () => {
            console.log('Extension loaded/updated. Injecting into open anime tabs...');
            try {
                const tabs = await chrome.tabs.query({});
                for (const tab of tabs) {
                    if (isSupportedAnimeUrl(tab.url)) {
                        await this.injectIfSupported(tab.id);
                    }
                }
            } catch (e) {}
        });
    }

    async injectIfSupported(tabId, frameId = null) {
        try {
            const tab = await chrome.tabs.get(tabId);
            if (!tab || !isSupportedAnimeUrl(tab.url)) return;
            const target = (typeof frameId === 'number' && frameId >= 0)
                ? { tabId, frameIds: [frameId] }
                : { tabId, allFrames: true };
            await chrome.scripting.executeScript({
                target,
                files: ['content.js']
            });
        } catch (e) {
            // Ignore closed tabs or transient restricted frames
        }
    }

    // Serialize state read-modify-write operations to prevent MV3 race conditions
    enqueue(fn) {
        this.stateQueue = this.stateQueue.then(fn, fn);
        return this.stateQueue;
    }

    clearTabTimer(tabId) {
        const key = String(tabId);
        const timer = this.tabTimers.get(key);
        if (timer) {
            clearTimeout(timer);
            this.tabTimers.delete(key);
        }
    }

    clearAllTabTimers() {
        for (const timer of this.tabTimers.values()) {
            clearTimeout(timer);
        }
        this.tabTimers.clear();
    }

    scheduleTabDeadline(tabId, deadlineMs) {
        const key = String(tabId);
        const delay = Math.max(50, deadlineMs - Date.now());
        this.clearTabTimer(key);
        const timer = setTimeout(() => {
            this.tabTimers.delete(key);
            this.enqueue(() => this.handleTabDeadline(key));
        }, delay);
        this.tabTimers.set(key, timer);
    }

    sweepExpiredDeadlines(store, now = Date.now()) {
        let changed = false;
        for (const [id, state] of Object.entries(store.tabStates)) {
            if (!state) continue;
            if (state.pendingClearAt && now >= state.pendingClearAt) {
                this.clearTabTimer(id);
                delete store.tabStates[id];
                changed = true;
                continue;
            }
            if (state.metadataOnlyUntil && now >= state.metadataOnlyUntil) {
                state.metadataOnlyUntil = null;
                changed = true;
            }
            if (state.transitionUntil && now >= state.transitionUntil) {
                state.transitionUntil = null;
                changed = true;
            }
            if (state.pauseHoldUntil && now >= state.pauseHoldUntil) {
                state.pauseHoldUntil = null;
                state.wasPlaying = false;
                changed = true;
            }
        }
        return changed;
    }

    async handleTabDeadline(tabId) {
        const store = await this.loadState();
        if (this.sweepExpiredDeadlines(store)) {
            await this.saveState(store);
        }
        await this.syncBestTab(store);
    }

    async loadState() {
        try {
            if (chrome.storage.session) {
                const data = await chrome.storage.session.get([
                    'tabStates',
                    'currentActivity',
                    'lastServerOk',
                    'lastDiscordOk',
                    'sessionStartTime',
                    'sessionEndedAt'
                ]);
                return {
                    tabStates: data.tabStates || {},
                    currentActivity: data.currentActivity || null,
                    lastServerOk: Boolean(data.lastServerOk),
                    lastDiscordOk: Boolean(data.lastDiscordOk),
                    sessionStartTime: data.sessionStartTime || null,
                    sessionEndedAt: data.sessionEndedAt || null
                };
            }
        } catch (e) {}
        return this.memoryState;
    }

    async saveState(store) {
        this.memoryState = store;
        try {
            if (chrome.storage.session) {
                await chrome.storage.session.set(store);
            }
        } catch (e) {}
    }

    async getSettings() {
        const defaults = {
            privacyMode: false,
            showEpisode: true,
            showProgress: true,
            showSiteBadge: true
        };
        try {
            const stored = await chrome.storage.local.get(Object.keys(defaults));
            return {
                privacyMode: stored.privacyMode !== undefined ? stored.privacyMode : defaults.privacyMode,
                showEpisode: stored.showEpisode !== undefined ? stored.showEpisode : defaults.showEpisode,
                showProgress: stored.showProgress !== undefined ? stored.showProgress : defaults.showProgress,
                showSiteBadge: stored.showSiteBadge !== undefined ? stored.showSiteBadge : defaults.showSiteBadge
            };
        } catch (e) {
            return defaults;
        }
    }

    async handleMessage(message, sender) {
        const tabId = sender.tab ? String(sender.tab.id) : 'default';
        const now = Date.now();

        switch (message.type) {
            case 'ANIME_UPDATE':
                return this.enqueue(async () => {
                    const store = await this.loadState();
                    const prev = store.tabStates[tabId] || {};
                    const wasReloading = Boolean(prev.pendingClearAt);
                    const prevTitle = prev.metadata && prev.metadata.title;
                    const prevEp = prev.metadata && prev.metadata.episode;
                    const episodeChanged = Boolean(
                        prevTitle && (prevTitle !== message.data.title || prevEp !== message.data.episode)
                    );
                    const wasPlaying = Boolean(prev.wasPlaying || isPlaybackActive(prev.playback));
                    const playback = {
                        progress: message.data.progress,
                        duration: message.data.duration,
                        isPlaying: message.data.isPlaying,
                        isPaused: message.data.isPaused,
                        ended: Boolean(message.data.ended)
                    };
                    const incomingPlaying = isPlaybackActive(playback);

                    let transitionUntil = null;
                    if (!incomingPlaying) {
                        if ((wasReloading || episodeChanged) && (wasPlaying || wasReloading)) {
                            transitionUntil = now + TRANSITION_PAUSE_GRACE_MS;
                        } else if (prev.transitionUntil && now < prev.transitionUntil) {
                            transitionUntil = prev.transitionUntil;
                        }
                    }

                    let pauseHoldUntil = null;
                    if (!incomingPlaying) {
                        if (playback.ended && wasPlaying) {
                            pauseHoldUntil = (prev.pauseHoldUntil && now < prev.pauseHoldUntil)
                                ? prev.pauseHoldUntil
                                : (now + TRANSITION_PAUSE_GRACE_MS);
                        } else if (transitionUntil && now < transitionUntil) {
                            pauseHoldUntil = transitionUntil;
                        } else if (wasPlaying) {
                            pauseHoldUntil = (prev.pauseHoldUntil && now < prev.pauseHoldUntil)
                                ? prev.pauseHoldUntil
                                : (now + PAUSE_DEBOUNCE_MS);
                        }
                    }

                    store.tabStates[tabId] = {
                        metadata: {
                            title: message.data.title,
                            episode: message.data.episode,
                            site: message.data.site,
                            url: message.data.url,
                            coverArt: message.data.coverArt,
                            themeColor: message.data.themeColor || null
                        },
                        playback,
                        updatedAt: now,
                        pendingClearAt: null,
                        metadataOnlyUntil: null,
                        transitionUntil,
                        pauseHoldUntil,
                        wasPlaying: incomingPlaying ? true : (pauseHoldUntil ? wasPlaying : false)
                    };
                    if (incomingPlaying) {
                        this.clearTabTimer(tabId);
                    }
                    await this.saveState(store);
                    await this.syncBestTab(store, tabId);
                    return { success: true };
                });

            case 'ANIME_METADATA_UPDATE':
                return this.enqueue(async () => {
                    const store = await this.loadState();
                    const prev = store.tabStates[tabId] || {};
                    const wasReloading = Boolean(prev.pendingClearAt);
                    const prevTitle = prev.metadata && prev.metadata.title;
                    const prevEp = prev.metadata && prev.metadata.episode;
                    const episodeChanged = Boolean(
                        prevTitle && (prevTitle !== message.data.title || prevEp !== message.data.episode)
                    );
                    const wasPlaying = Boolean(prev.wasPlaying || isPlaybackActive(prev.playback));
                    const isTransition = wasReloading || episodeChanged;

                    store.tabStates[tabId] = {
                        metadata: message.data,
                        playback: isTransition ? null : (prev.playback || null),
                        updatedAt: now,
                        pendingClearAt: null,
                        transitionUntil: isTransition
                            ? (now + TRANSITION_PAUSE_GRACE_MS)
                            : (prev.transitionUntil && now < prev.transitionUntil ? prev.transitionUntil : null),
                        metadataOnlyUntil: isTransition ? (now + METADATA_WAIT_MS) : null,
                        pauseHoldUntil: null,
                        wasPlaying
                    };
                    await this.saveState(store);
                    await this.syncBestTab(store, tabId);
                    return { success: true };
                });

            case 'ANIME_PLAYBACK_UPDATE':
                return this.enqueue(async () => {
                    const store = await this.loadState();
                    const prev = store.tabStates[tabId] || {};
                    const wasPlaying = Boolean(prev.wasPlaying || isPlaybackActive(prev.playback));
                    const playback = Object.assign({}, message.data, {
                        ended: Boolean(message.data.ended)
                    });
                    const incomingPlaying = isPlaybackActive(playback);
                    const inTransition = Boolean(prev.transitionUntil && now < prev.transitionUntil);
                    const transitionUntil = incomingPlaying ? null : (inTransition ? prev.transitionUntil : null);

                    let pauseHoldUntil = null;
                    if (!incomingPlaying) {
                        if (playback.ended && wasPlaying) {
                            pauseHoldUntil = (prev.pauseHoldUntil && now < prev.pauseHoldUntil)
                                ? prev.pauseHoldUntil
                                : (now + TRANSITION_PAUSE_GRACE_MS);
                        } else if (inTransition) {
                            pauseHoldUntil = prev.transitionUntil;
                        } else if (wasPlaying) {
                            pauseHoldUntil = (prev.pauseHoldUntil && now < prev.pauseHoldUntil)
                                ? prev.pauseHoldUntil
                                : (now + PAUSE_DEBOUNCE_MS);
                        }
                    }

                    store.tabStates[tabId] = {
                        metadata: prev.metadata || null,
                        playback,
                        updatedAt: now,
                        pendingClearAt: prev.pendingClearAt || null,
                        metadataOnlyUntil: null,
                        transitionUntil,
                        pauseHoldUntil,
                        wasPlaying: incomingPlaying ? true : (pauseHoldUntil ? wasPlaying : false)
                    };
                    if (incomingPlaying && !prev.pendingClearAt) {
                        this.clearTabTimer(tabId);
                    }
                    await this.saveState(store);
                    await this.syncBestTab(store, tabId);
                    return { success: true };
                });

            case 'ANIME_CLEAR':
                return this.enqueue(async () => {
                    const store = await this.loadState();
                    if (message.reason === 'unload' || message.reason === 'navigation') {
                        if (store.tabStates[tabId]) {
                            if (!store.tabStates[tabId].pendingClearAt) {
                                store.tabStates[tabId].pendingClearAt = now + CLEAR_GRACE_MS;
                            }
                            store.tabStates[tabId].pauseHoldUntil = null;
                            store.tabStates[tabId].metadataOnlyUntil = null;
                            await this.saveState(store);
                            await this.syncBestTab(store);
                        }
                    } else {
                        this.clearTabTimer(tabId);
                        if (store.tabStates[tabId]) {
                            delete store.tabStates[tabId];
                            await this.saveState(store);
                        }
                        await this.syncBestTab(store);
                    }
                    return { success: true };
                });

            case 'CLEAR_PRESENCE':
                return this.enqueue(async () => {
                    this.clearAllTabTimers();
                    const store = await this.loadState();
                    store.tabStates = {};
                    store.currentActivity = null;
                    store.sessionStartTime = null;
                    store.sessionEndedAt = null;
                    await this.saveState(store);
                    await this.clearServerActivity();
                    return { success: true };
                });

            case 'GET_STATUS':
                return this.enqueue(async () => {
                    if (message.forceRetry) {
                        this.nativeRetryAfter = 0;
                    }
                    return this.getStatus(true, true);
                });

            default:
                return { success: false, error: 'Unknown message type' };
        }
    }

    async pruneClosedTabs(store) {
        const keys = Object.keys(store.tabStates).filter(k => k !== 'default');
        if (keys.length === 0) return;
        try {
            const tabs = await chrome.tabs.query({});
            const openIds = new Set(tabs.map(t => String(t.id)));
            let changed = false;
            for (const id of keys) {
                if (!openIds.has(id)) {
                    delete store.tabStates[id];
                    changed = true;
                }
            }
            if (changed) {
                await this.saveState(store);
            }
        } catch (e) {}
    }

    async selectBestTabId(store) {
        await this.pruneClosedTabs(store);
        if (this.sweepExpiredDeadlines(store)) {
            await this.saveState(store);
        }
        const entries = Object.entries(store.tabStates).filter(([, s]) => s && s.metadata && s.metadata.title);
        if (entries.length === 0) return null;

        const nonPending = entries.filter(([, s]) => !s.pendingClearAt);
        const candidates = nonPending.length > 0 ? nonPending : entries;

        // 1. Prefer an actively playing tab
        const playing = candidates
            .filter(([, s]) => isPlaybackActive(s.playback))
            .sort((a, b) => (b[1].updatedAt || 0) - (a[1].updatedAt || 0));
        if (playing.length > 0) return playing[0][0];

        // 2. Otherwise prefer the currently focused browser tab
        try {
            const [activeTab] = await chrome.tabs.query({ active: true, currentWindow: true });
            if (activeTab) {
                const activeId = String(activeTab.id);
                if (candidates.some(([id]) => id === activeId)) {
                    return activeId;
                }
            }
        } catch (e) {}

        // 3. Fallback to most recently updated tab
        candidates.sort((a, b) => (b[1].updatedAt || 0) - (a[1].updatedAt || 0));
        return candidates[0][0];
    }

    async syncBestTab(store, sourceTabId = null) {
        const now = Date.now();
        const bestId = await this.selectBestTabId(store);
        if (!bestId) {
            if (store.currentActivity) {
                store.currentActivity = null;
                store.sessionEndedAt = now;
                await this.saveState(store);
                await this.clearServerActivity();
            }
            return;
        }

        // Only push if the source tab is the active/winning tab (or on tab switch/settings change)
        if (sourceTabId && sourceTabId !== bestId) {
            return;
        }

        const state = store.tabStates[bestId];
        if (state.pendingClearAt && now < state.pendingClearAt) {
            this.scheduleTabDeadline(bestId, state.pendingClearAt);
            return;
        }

        if (!state.playback && state.metadataOnlyUntil && now < state.metadataOnlyUntil && store.currentActivity) {
            this.scheduleTabDeadline(bestId, state.metadataOnlyUntil);
            return;
        }

        const isEffectivelyPaused = Boolean(
            state.playback && (state.playback.isPaused || !state.playback.isPlaying || state.playback.ended)
        );
        if (isEffectivelyPaused && state.pauseHoldUntil && now < state.pauseHoldUntil && store.currentActivity) {
            this.scheduleTabDeadline(bestId, state.pauseHoldUntil);
            return;
        }

        const metadata = state.metadata;
        const playback = state.playback || {
            progress: 0,
            duration: 0,
            isPlaying: true,
            isPaused: false
        };

        if (!store.sessionStartTime || (store.sessionEndedAt && (now - store.sessionEndedAt) > SESSION_RESUME_WINDOW_MS)) {
            store.sessionStartTime = Math.floor(now / 1000);
        }
        store.sessionEndedAt = null;

        const settings = await this.getSettings();
        const activityData = Object.assign({}, metadata, playback, settings, {
            sessionStartTime: store.sessionStartTime,
            timestamp: now
        });

        store.currentActivity = activityData;
        await this.saveState(store);
        await this.sendToServer(activityData);
    }

    async loadNativeHint() {
        if (this.nativeInstalled !== null) return this.nativeInstalled;
        try {
            const data = await chrome.storage.local.get(['nativeHostInstalled']);
            if (typeof data.nativeHostInstalled === 'boolean') {
                this.nativeInstalled = data.nativeHostInstalled;
            }
        } catch (e) {}
        return this.nativeInstalled;
    }

    async saveNativeHint(installed) {
        if (this.nativeInstalled === installed) return;
        this.nativeInstalled = installed;
        try {
            await chrome.storage.local.set({ nativeHostInstalled: installed });
        } catch (e) {}
    }

    cancelIdleDisconnect() {
        if (this.idleDisconnectTimer) {
            clearTimeout(this.idleDisconnectTimer);
            this.idleDisconnectTimer = null;
        }
    }

    scheduleIdleDisconnect(delayMs = NATIVE_IDLE_DISCONNECT_MS) {
        this.cancelIdleDisconnect();
        if (!this.nativePort) return;
        this.idleDisconnectTimer = setTimeout(() => {
            this.idleDisconnectTimer = null;
            this.enqueue(async () => {
                if (!this.nativePort) return;
                const store = await this.loadState();
                await this.pruneClosedTabs(store);
                if (Object.keys(store.tabStates).length === 0) {
                    await this.disconnectNativePort('idle');
                }
            });
        }, delayMs);
    }

    async disconnectNativePort(reason = 'idle') {
        this.cancelIdleDisconnect();
        const port = this.nativePort;
        this.nativePort = null;

        for (const [, entry] of this.nativePending) {
            clearTimeout(entry.timer);
            entry.reject(new Error(`Native host disconnected (${reason})`));
        }
        this.nativePending.clear();

        if (port) {
            try {
                port.disconnect();
            } catch (e) {}
        }

        if (reason === 'idle') {
            const store = await this.loadState();
            store.lastServerOk = false;
            store.lastDiscordOk = false;
            await this.saveState(store);
            await this.updateToolbarIcon(false, false, null, true);
        }
    }

    ensureNativePort() {
        if (this.nativePort) return this.nativePort;
        if (!chrome.runtime || typeof chrome.runtime.connectNative !== 'function') {
            return null;
        }
        if (Date.now() < this.nativeRetryAfter) {
            return null;
        }

        try {
            const port = chrome.runtime.connectNative(NATIVE_HOST_NAME);
            this.nativePort = port;

            port.onMessage.addListener((msg) => {
                if (!msg || typeof msg !== 'object') return;
                this.lastNativeError = '';
                this.saveNativeHint(true);

                if (msg.reqId !== undefined && this.nativePending.has(msg.reqId)) {
                    const entry = this.nativePending.get(msg.reqId);
                    this.nativePending.delete(msg.reqId);
                    clearTimeout(entry.timer);
                    entry.resolve(msg);
                }

                if (msg.type === 'status') {
                    this.enqueue(() => this.applyServerStatus(
                        Boolean(msg.connected),
                        Boolean(msg.discord),
                        true
                    ));
                }
            });

            port.onDisconnect.addListener(() => {
                const lastErr = chrome.runtime.lastError ? chrome.runtime.lastError.message : '';
                if (lastErr) {
                    this.lastNativeError = lastErr;
                    console.warn('Anime Rich Presence [Native]:', lastErr);
                }
                if (this.nativePort === port) {
                    this.nativePort = null;
                }
                this.cancelIdleDisconnect();

                for (const [, entry] of this.nativePending) {
                    clearTimeout(entry.timer);
                    entry.reject(new Error(lastErr || 'Native host disconnected'));
                }
                this.nativePending.clear();

                const missingHost = /not found|forbidden|disallowed|access/i.test(lastErr);
                if (missingHost) {
                    this.nativeRetryAfter = Date.now() + NATIVE_RETRY_COOLDOWN_MS;
                    this.saveNativeHint(false);
                } else if (lastErr) {
                    this.nativeRetryAfter = Date.now() + 2000;
                }
            });

            return port;
        } catch (err) {
            this.lastNativeError = err && err.message ? err.message : String(err);
            console.warn('Anime Rich Presence [Native]:', this.lastNativeError);
            this.nativeRetryAfter = Date.now() + NATIVE_RETRY_COOLDOWN_MS;
            this.saveNativeHint(false);
            return null;
        }
    }

    sendNativeRequest(payload, timeoutMs = 3000) {
        this.cancelIdleDisconnect();
        const port = this.ensureNativePort();
        if (!port) {
            return Promise.reject(new Error('Native host unavailable'));
        }

        const reqId = ++this.nativeReqCounter;
        return new Promise((resolve, reject) => {
            const timer = setTimeout(() => {
                if (this.nativePending.has(reqId)) {
                    this.nativePending.delete(reqId);
                    reject(new Error('Native host request timed out'));
                }
            }, timeoutMs);

            this.nativePending.set(reqId, { resolve, reject, timer });

            try {
                port.postMessage(Object.assign({}, payload, { reqId }));
            } catch (err) {
                clearTimeout(timer);
                this.nativePending.delete(reqId);
                reject(err);
            }
        });
    }

    async updateToolbarIcon(connected, discord, currentAnime, nativeStandby = false) {
        let mode = 'dim';
        let title = 'Anime Rich Presence • Desktop App Disconnected';

        if (connected && discord) {
            mode = 'active';
            title = (currentAnime && currentAnime.title)
                ? `Anime Rich Presence • ${currentAnime.title}`
                : 'Anime Rich Presence • Connected to Discord';
        } else if (connected) {
            mode = 'standby';
            title = 'Anime Rich Presence • Waiting for Discord';
        } else if (nativeStandby) {
            mode = 'dim';
            title = 'Anime Rich Presence • Standby (starts on anime tabs)';
        }

        const iconKey = `${mode}|${title}`;
        if (this.lastIconKey === iconKey) return;
        this.lastIconKey = iconKey;

        try {
            await chrome.action.setIcon({
                path: {
                    16: `icons/icon-${mode}-16.png`,
                    32: `icons/icon-${mode}-32.png`,
                    48: `icons/icon-${mode}-48.png`,
                    128: `icons/icon-${mode}-128.png`
                }
            });
            await chrome.action.setTitle({ title });
        } catch (e) {}
    }

    async sendToServer(activityData) {
        if (!activityData || !activityData.title) return false;

        try {
            const res = await this.sendNativeRequest({ type: 'update', data: activityData }, 3000);
            if (res && res.success) {
                await this.saveNativeHint(true);
                await this.updateToolbarIcon(true, Boolean(res.discord), activityData);
                return true;
            }
        } catch (err) {
            // Fall back to HTTP server mode if native host is unavailable
        }

        try {
            const res = await fetch(`${this.serverUrl}/update`, {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify(activityData)
            });
            if (res.ok) {
                const body = await res.json().catch(() => ({}));
                await this.updateToolbarIcon(true, Boolean(body.discord), activityData);
                this.ensureEventStream();
                return true;
            }
            return false;
        } catch (err) {
            await this.updateToolbarIcon(false, false, null);
            return false;
        }
    }

    async clearServerActivity() {
        if (this.nativePort) {
            try {
                await this.sendNativeRequest({ type: 'clear' }, NATIVE_CLEAR_TIMEOUT_MS);
            } catch (err) {}
            this.scheduleIdleDisconnect(NATIVE_IDLE_DISCONNECT_MS);
            return;
        }

        try {
            await fetch(`${this.serverUrl}/clear`, { method: 'POST' });
        } catch (err) {}
    }

    async checkAndResyncIfNeeded() {
        await this.loadNativeHint();
        const store = await this.loadState();
        await this.pruneClosedTabs(store);
        if (this.sweepExpiredDeadlines(store)) {
            await this.saveState(store);
            await this.syncBestTab(store);
        }
        const hasTabs = Object.keys(store.tabStates).length > 0;

        if (this.nativePort && !hasTabs) {
            this.scheduleIdleDisconnect(NATIVE_IDLE_DISCONNECT_MS);
        }

        await this.getStatus(true, hasTabs);
        if (!this.nativePort && this.nativeInstalled !== true) {
            this.ensureEventStream();
        }
    }

    ensureEventStream() {
        if (this.sseActive || this.nativePort) return;
        if (this.sseRetryTimer) {
            clearTimeout(this.sseRetryTimer);
            this.sseRetryTimer = null;
        }
        this.connectEventStream();
    }

    async connectEventStream() {
        if (this.sseActive) return;
        this.sseActive = true;

        try {
            const res = await fetch(`${this.serverUrl}/events`, {
                headers: { 'Accept': 'text/event-stream' }
            });
            if (!res.ok || !res.body) {
                throw new Error(`HTTP ${res.status}`);
            }

            this.sseRetryMs = 2000;
            const reader = res.body.getReader();
            const decoder = new TextDecoder();
            let buffer = '';

            while (true) {
                const { value, done } = await reader.read();
                if (done) break;
                buffer += decoder.decode(value, { stream: true });

                let sepIdx;
                while ((sepIdx = buffer.indexOf('\n\n')) !== -1) {
                    const rawEvent = buffer.slice(0, sepIdx);
                    buffer = buffer.slice(sepIdx + 2);
                    for (const line of rawEvent.split('\n')) {
                        if (line.startsWith('data:')) {
                            try {
                                const payload = JSON.parse(line.slice(5).trim());
                                await this.enqueue(() => this.applyServerStatus(
                                    Boolean(payload.connected),
                                    Boolean(payload.discord),
                                    true
                                ));
                            } catch (e) {}
                        }
                    }
                }
            }
        } catch (err) {
            // Stream closed or backend offline -> immediately dim toolbar icon
        } finally {
            this.sseActive = false;
            if (!this.nativePort) {
                const standby = this.nativeInstalled === true;
                await this.enqueue(() => this.applyServerStatus(false, false, false, standby));
                if (!standby) {
                    this.sseRetryTimer = setTimeout(() => this.ensureEventStream(), this.sseRetryMs);
                    this.sseRetryMs = Math.min(15000, this.sseRetryMs * 2);
                }
            }
        }
    }

    async applyServerStatus(connected, discord, resyncOnReconnect = false, nativeStandby = false) {
        const store = await this.loadState();
        const reconnected = (!store.lastServerOk && connected) || (!store.lastDiscordOk && discord);
        store.lastServerOk = connected;
        store.lastDiscordOk = discord;
        await this.saveState(store);

        await this.updateToolbarIcon(connected, discord, store.currentActivity, nativeStandby);

        if (resyncOnReconnect && reconnected && connected && Object.keys(store.tabStates).length > 0) {
            await this.syncBestTab(store);
        }

        return {
            connected,
            discord,
            currentAnime: store.currentActivity,
            standby: nativeStandby && !connected,
            nativeError: connected ? '' : this.lastNativeError
        };
    }

    async getStatus(resyncOnReconnect = false, wakeNative = false) {
        await this.loadNativeHint();
        const store = await this.loadState();
        const hasTabs = Object.keys(store.tabStates).length > 0;

        if (this.nativePort || wakeNative) {
            try {
                const data = await this.sendNativeRequest({ type: 'status' }, 3000);
                await this.saveNativeHint(true);
                const result = await this.applyServerStatus(
                    Boolean(data.connected),
                    Boolean(data.discord),
                    resyncOnReconnect,
                    false
                );
                if (!hasTabs) {
                    this.scheduleIdleDisconnect(NATIVE_IDLE_DISCONNECT_MS);
                }
                return result;
            } catch (err) {
                // Fall back to HTTP status probe if native host is unavailable
            }
        }

        if (!wakeNative && this.nativeInstalled === true && !hasTabs) {
            return this.applyServerStatus(false, false, false, true);
        }

        let connected = false;
        let discord = false;

        try {
            const res = await fetch(`${this.serverUrl}/status`);
            if (res.ok) {
                const data = await res.json();
                connected = Boolean(data.connected);
                discord = Boolean(data.discord);
                this.ensureEventStream();
            }
        } catch (err) {}

        return this.applyServerStatus(connected, discord, resyncOnReconnect, false);
    }
}

new BackgroundService();
