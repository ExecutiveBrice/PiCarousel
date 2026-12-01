"use strict";

const REFRESH_MS = 15000;
const MEDIA_TIMEOUT_MS = 10000;
const RETRY_MS = 1000;

const screen = document.querySelector("#screen");
const message = document.querySelector("#message");
const wifiSetup = document.querySelector("#wifi-setup");
const wifiCode = document.querySelector("#wifi-code");
const localKiosk = ["127.0.0.1", "localhost", "[::1]"].includes(location.hostname);
let state = null;
let snapshot = null;
let preload = null;
let epoch = 0;
let consecutiveFailures = 0;
let reachable = true;
let view = null;
let preview = false;
let previewItems = [];
let previewRevision = 0;
let socket = null;
let reconnectAt = 0;
let refreshing = false;
let refreshAgain = false;
let refreshTimer;
let reported = "";
let lastReport = 0;
let reporting = false;
let reportAgain = false;
let blackoutTimer;

function canShowWifiSetup() {
    return localKiosk && !preview && !state?.media && !state?.blackout;
}

wifiCode.addEventListener("load", () => { wifiSetup.hidden = !canShowWifiSetup(); });
wifiCode.addEventListener("error", () => { wifiSetup.hidden = true; });

async function reportOutput() {
    if (preview || !reachable || !state) {
        return;
    }
    if (reporting) {
        reportAgain = true;
        return;
    }
    const visible = view?.ready && !view.failed ? state.media : null;
    const body = JSON.stringify({
        media_id: visible?.id ?? null,
        status: visible ? state.status : "idle",
        blackout: Boolean(state.blackout),
    });
    if (body === reported && Date.now() - lastReport < 55000) {
        return;
    }
    reporting = true;
    try {
        const response = await fetch("/api/v1/kiosk/report", {
            method: "POST",
            headers: {"Content-Type": "application/json", "X-PiCarousel-Kiosk": "1"},
            body, signal: AbortSignal.timeout(3000),
        });
        if (response.ok) {
            reported = body;
            lastReport = Date.now();
        }
    } catch { /* La lecture continue, le prochain rafraîchissement rappellera le serveur. */ }
    finally {
        reporting = false;
        if (reportAgain) {
            reportAgain = false;
            reportOutput();
        }
    }
}

function showMessage(text) {
    message.textContent = text;
    message.hidden = text === "";
}

function releaseMedia(element) {
    element.remove();
    if (element.tagName === "VIDEO") {
        element.pause();
        element.removeAttribute("src");
        element.load();
    } else {
        element.removeAttribute("src");
    }
}

function mediaSource(item) {
    return !preview && item.local_url ? item.local_url : item.url;
}

function updatePreload() {
    let queue = preview ? previewItems : snapshot?.queue ?? [];
    if (!preview && !reachable) queue = queue.filter((entry) => !entry.scheduled);
    const index = queue.findIndex((entry) => entry.id === state?.media?.id);
    const next = preview || !reachable ? queue[(index + 1) % queue.length]
        : state?.playback_id === snapshot?.playback_id ? snapshot?.next_media : snapshot?.media;
    const candidate = next && (!state?.media || mediaSource(next) !== mediaSource(state.media)) ? next : null;
    if (preload?.url === (candidate ? mediaSource(candidate) : undefined)) {
        return;
    }
    if (preload) {
        releaseMedia(preload.element);
        preload = null;
    }
    if (candidate) {
        const element = document.createElement(candidate.kind === "video" ? "video" : "img");
        if (candidate.kind === "video") {
            element.preload = "metadata";
            element.muted = true;
        }
        element.src = mediaSource(candidate);
        preload = {url: mediaSource(candidate), element};
    }
}

function releaseView() {
    if (!view) {
        return;
    }
    const previous = view;
    view = null;
    clearTimeout(previous.timer);
    clearTimeout(previous.watchdog);
    previous.listeners.abort();
    releaseMedia(previous.element);
}

function scheduleAdvance(current) {
    if (view === current && state.status === "playing" && current.ready &&
        current.remaining !== null && current.timer === undefined && !current.advancing) {
        current.deadline = performance.now() + current.remaining;
        current.timer = setTimeout(() => {
            current.timer = undefined;
            current.remaining = 0;
            advance(current);
        }, current.remaining);
    }
}

function watchdog(current) {
    clearTimeout(current.watchdog);
    current.watchdog = setTimeout(() => {
        if (view === current && current.video && current.ready && state.status === "playing"
                && performance.now() - current.lastProgress < MEDIA_TIMEOUT_MS) {
            watchdog(current);
        } else {
            markFailed(current);
        }
    }, MEDIA_TIMEOUT_MS);
}

function markFailed(current) {
    if (view !== current || current.failed || current.advancing) {
        return;
    }
    clearTimeout(current.watchdog);
    clearTimeout(current.timer);
    current.timer = undefined;
    current.ready = true;
    current.failed = true;
    consecutiveFailures += 1;
    const queueSize = preview ? previewItems.length : snapshot?.queue.length ?? 0;
    const exhausted = consecutiveFailures >= Math.max(1, queueSize);
    current.remaining = exhausted ? REFRESH_MS : RETRY_MS;
    current.element.hidden = true;
    if (current.video) {
        current.element.pause();
    }
    showMessage(exhausted ? "Aucun média disponible. Nouvelle tentative automatique." : "");
    reportOutput();
    scheduleAdvance(current);
}

function markReady(current) {
    if (view !== current || current.failed) {
        return;
    }
    clearTimeout(current.watchdog);
    if (!current.ready && state.transition !== "cut") {
        current.element.classList.add(`media-${state.transition}`);
    }
    current.ready = true;
    current.lastProgress = performance.now();
    if (current.video && state.status === "playing") watchdog(current);
    consecutiveFailures = 0;
    showMessage("");
    reportOutput();
    scheduleAdvance(current);
}

function setTransport(current) {
    if (current.video) {
        current.element.volume = (state.volume ?? 100) / 100;
        current.element.muted = !state.audio || Boolean(state.blackout) || Boolean(current.autoplayMuted);
    }
    if (state.status === "paused") {
        if (current.ready) clearTimeout(current.watchdog);
        if (current.timer !== undefined) {
            clearTimeout(current.timer);
            current.timer = undefined;
            current.remaining = Math.max(0, current.deadline - performance.now());
        }
        if (current.video) {
            current.element.pause();
        }
        return;
    }
    if (current.video && !current.failed && current.element.paused) {
        watchdog(current);
        current.element.play().catch((error) => {
            if (view === current && error.name !== "AbortError" && state.status === "playing") {
                if (error.name === "NotAllowedError" && !current.element.muted) {
                    current.element.muted = true;
                    current.autoplayMuted = true;
                    current.element.play().catch(() => markFailed(current));
                } else {
                    markFailed(current);
                }
            }
        });
    }
    scheduleAdvance(current);
}

function showOutput() {
    clearTimeout(blackoutTimer);
    const remaining = Date.parse(state.blackout_until) - Date.now();
    if (state.blackout && remaining <= 0) {
        state = {...state, blackout: false};
    }
    document.body.dataset.orientation = state.orientation ?? "auto";
    document.body.dataset.blackout = String(Boolean(state.blackout));
    if (!canShowWifiSetup()) wifiSetup.hidden = true;
    if (state.blackout && remaining > 0) {
        blackoutTimer = setTimeout(() => {
            showOutput();
            if (view) setTransport(view);
            reportOutput();
        }, remaining);
    }
}

function applyState(next) {
    const changed = state?.playback_id !== next.playback_id;
    state = next;
    showOutput();
    if (!state.media) {
        releaseView();
        updatePreload();
        document.body.style.setProperty("--player-background", state.background ?? "#000000");
        showMessage("Aucun média à diffuser.");
        if (canShowWifiSetup()) wifiCode.src = `/api/v1/kiosk/wifi-qr?v=${Date.now()}`;
        reportOutput();
        return;
    }
    if (!changed && view) {
        setTransport(view);
        return;
    }

    releaseView();
    document.body.style.setProperty("--player-background", state.background ?? "#000000");
    document.body.style.setProperty("--player-fit", state.fit === "stretch" ? "fill" : state.fit ?? "contain");
    const video = state.media.kind === "video";
    let element;
    if (preload?.url === mediaSource(state.media)) {
        element = preload.element;
        preload = null;
        if (element.error || (!video && element.complete && !element.naturalWidth)) {
            releaseMedia(element);
            element = null;
        }
    }
    const reused = Boolean(element);
    element ??= document.createElement(video ? "video" : "img");
    const current = {
        id: state.playback_id,
        element,
        video,
        ready: false,
        failed: false,
        advancing: false,
        listeners: new AbortController(),
        remaining: state.duration_seconds === null ? null : state.duration_seconds * 1000,
    };
    view = current;
    const {signal} = current.listeners;
    element.addEventListener("error", () => markFailed(current), { once: true, signal });
    if (video) {
        element.muted = !state.audio;
        element.playsInline = true;
        element.preload = "auto";
        element.loop = current.remaining !== null;
        element.addEventListener("loadeddata", () => {
            if (view === current && state.status === "paused") {
                markReady(current);
            }
        }, {signal});
        element.addEventListener("playing", () => markReady(current), {signal});
        element.addEventListener("timeupdate", () => {
            if (element.currentTime !== current.previousTime) {
                current.previousTime = element.currentTime;
                current.lastProgress = performance.now();
            }
        }, {signal});
        element.addEventListener("waiting", () => {
            if (view === current && state.status === "playing" && !current.failed) {
                watchdog(current);
            }
        }, {signal});
        element.addEventListener("ended", () => advance(current), {signal});
    } else {
        element.alt = state.media.name;
        element.addEventListener("load", () => markReady(current), { once: true, signal });
    }
    screen.replaceChildren(element);
    watchdog(current);
    if (!reused) {
        element.src = mediaSource(state.media);
    } else if ((!video && element.complete && element.naturalWidth) ||
               (video && state.status === "paused" && element.readyState >= 2)) {
        markReady(current);
    }
    setTransport(current);
    updatePreload();
}

function choosePreview(media) {
    applyState({
        media,
        status: media ? "playing" : "idle",
        playback_id: media ? `preview:${++previewRevision}:${media.id}` : null,
        duration_seconds: media?.kind === "image" ? 8 : null,
        transition: "cut",
    });
}

function accept(next, boundary = false) {
    const explicit = snapshot && !snapshot.playback_id?.startsWith("offline:")
        && next.command_revision !== snapshot.command_revision;
    snapshot = next;
    if (!view || explicit || boundary) {
        applyState(next);
    } else {
        // Les réglages de présentation et la file sont adoptés au prochain passage.
        state = {...state, status: next.transport, orientation: next.orientation,
            volume: next.volume, blackout: next.blackout, blackout_until: next.blackout_until};
        showOutput();
        setTransport(view);
        reportOutput();
        updatePreload();
    }
}

function advanceOffline() {
    const queue = snapshot.queue.filter((entry) => !entry.scheduled);
    // Un affichage prioritaire se termine même si la confirmation doit attendre le serveur.
    const index = queue.findIndex((entry) => entry.id === state.media.id);
    const next = state.source === "priority"
        ? queue.find((item) => item.id === snapshot.next_media?.id) ?? queue[0]
        : queue[(index + 1) % queue.length];
    if (!next) {
        releaseView();
        showMessage("Aucun média à diffuser.");
        return;
    }
    applyState({
        ...snapshot, media: next, playback_id: `offline:${++previewRevision}:${next.id}`,
        source: "playlist", duration_seconds: next.duration_seconds, status: "playing",
    });
}

async function advance(current) {
    if (view !== current || state.status !== "playing" || current.advancing) {
        return;
    }
    if (preview) {
        const previousIndex = previewItems.findIndex((entry) => entry.id === state.media.id);
        choosePreview(previewItems[(previousIndex + 1) % previewItems.length]);
        return;
    }
    if (!reachable) {
        advanceOffline();
        return;
    }

    current.advancing = true;
    try {
        let response;
        if (!current.id.startsWith("offline:")) {
            response = await fetch("/api/v1/kiosk/advance", {
                method: "POST",
                headers: { "Content-Type": "application/json", "X-PiCarousel-Kiosk": "1" },
                body: JSON.stringify({ playback_id: current.id }),
                signal: AbortSignal.timeout(3000),
            });
        }
        if (!response || response.status === 409) {
            response = await fetch("/api/v1/kiosk/state", { signal: AbortSignal.timeout(3000) });
        }
        if (!response.ok) {
            throw new Error(`HTTP ${response.status}`);
        }
        const next = await response.json();
        if (view === current) {
            epoch += 1;
            accept(next, true);
        }
    } catch {
        reachable = false;
        if (view === current && state.status === "playing") {
            advanceOffline();
            refresh();
        }
    } finally {
        current.advancing = false;
        if (view === current) {
            setTransport(current);
        }
    }
}

function connectEvents() {
    if (socket || preview || Date.now() < reconnectAt) {
        return;
    }
    const url = new URL("/api/v1/kiosk/events", location.href);
    url.protocol = location.protocol === "https:" ? "wss:" : "ws:";
    socket = new WebSocket(url);
    socket.onmessage = () => refresh();
    socket.onclose = () => {
        socket = null;
        reconnectAt = Date.now() + 5000;
        setTimeout(connectEvents, 5000);
        refresh();
    };
}

async function refresh() {
    if (refreshing) {
        refreshAgain = true;
        return;
    }
    refreshing = true;
    const requestEpoch = epoch;
    clearTimeout(refreshTimer);
    try {
        if (!preview) {
            const response = await fetch("/api/v1/kiosk/state", { signal: AbortSignal.timeout(5000) });
            if (response.status === 403) {
                preview = true;
            } else {
                if (!response.ok) {
                    throw new Error(`HTTP ${response.status}`);
                }
                const next = await response.json();
                if (requestEpoch === epoch) {
                    reachable = true;
                    accept(next);
                }
                connectEvents();
            }
        }
        if (preview) {
            const response = await fetch("/api/v1/playlist", { signal: AbortSignal.timeout(5000) });
            if (!response.ok) {
                throw new Error(`HTTP ${response.status}`);
            }
            previewItems = (await response.json()).items;
            if (!view) {
                choosePreview(previewItems[0]);
            }
            updatePreload();
        }
    } catch {
        if (requestEpoch === epoch) {
            reachable = false;
        }
        if (!snapshot && !preview && !view) {
            try {
                const response = await fetch("/api/v1/kiosk/fallback", {signal: AbortSignal.timeout(3000)});
                if (response.ok && requestEpoch === epoch) {
                    const local = await response.json();
                    if (local.media) local.playback_id = `offline:${++previewRevision}:${local.media.id}`;
                    accept(local);
                }
            } catch { /* La prochaine tentative reste planifiée. */ }
        }
        if (!view && !snapshot) {
            showMessage("Catalogue indisponible. Nouvelle tentative automatique.");
        }
    } finally {
        refreshing = false;
        if (refreshAgain) {
            refreshAgain = false;
            refreshTimer = setTimeout(refresh, 0);
        } else {
            const interval = reachable && socket?.readyState === WebSocket.OPEN ? 60000 : REFRESH_MS;
            const boundary = snapshot?.refresh_at ? Date.parse(snapshot.refresh_at) - Date.now() : interval;
            const delay = boundary > 0 ? Math.min(interval, boundary) : REFRESH_MS;
            refreshTimer = setTimeout(refresh, delay);
        }
    }
}

refresh();

const watchdogConfig = new URL(location.href).hash.slice(1);
if (watchdogConfig) {
    const config = new URLSearchParams(watchdogConfig);
    const port = Number(config.get("pulse"));
    const token = config.get("token");
    if (location.hostname === "127.0.0.1" && Number.isInteger(port) && port > 1023 && port <= 65535
            && /^[a-zA-Z0-9_-]{32}$/.test(token ?? "")) {
        const sendPulse = () => fetch(`http://127.0.0.1:${port}/${token}`, {
            mode: "no-cors", cache: "no-store", signal: AbortSignal.timeout(3000),
        }).catch(() => {});
        sendPulse();
        setInterval(sendPulse, 15000);
    }
}
