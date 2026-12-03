const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../src/picarousel/web/assets/player.js"), "utf8");

class Element extends EventTarget {
    constructor(tag) {
        super();
        this.tagName = tag.toUpperCase();
        this.paused = true;
        this.children = [];
        this.dataset = {};
        this.style = new Map();
        this.style.setProperty = this.style.set.bind(this.style);
    }

    get child() { return this.children.find((elm) => elm.dataset.position === "center")?.children.at(-1); }
    append(child) { this.children.push(child); child.parentNode = this; }
    remove() {
        if (this.parentNode) {
            this.parentNode.children = this.parentNode.children.filter((child) => child !== this);
            this.parentNode = null;
        }
    }
    setAttribute(key, value) { this[key] = value; }
    hasAttribute(key) { return Object.hasOwn(this, key); }
    removeAttribute(key) { delete this[key]; }
    pause() { this.paused = true; }
    play() { this.paused = false; return Promise.resolve(); }
    load() { this.reset = true; }
}

const media = (id, kind = "image") => ({
    id, kind, url: `/api/v1/media/${id}`, name: `Média ${id}`,
    duration_seconds: kind === "image" ? 8 : null,
});
const a = media(1);
const b = media(2, "video");
const c = media(3);
const snapshot = (entry = a, changes = {}) => ({
    media: entry, queue: [a, b, c], next_media: b, status: "playing", transport: "playing",
    playback_id: `1:${entry.id}`, command_revision: 0, duration_seconds: entry.duration_seconds,
    transition: "cut", source: "playlist", ...changes,
});

function harness() {
    const screen = new Element("main");
    const message = new Element("p");
    const body = new Element("body");
    const timers = new Map();
    const requests = [];
    const elements = [];
    const sockets = [];
    let counter = 0;
    let now = 0;
    class Socket {
        static OPEN = 1;
        constructor(url) {
            this.url = url;
            this.readyState = Socket.OPEN;
            sockets.push(this);
        }
    }
    const runtime = vm.createContext({
        AbortController, AbortSignal, URL, WebSocket: Socket,
        location: {href: "http://127.0.0.1/player", protocol: "http:"},
        Date, performance: {now: () => now},
        document: {
            body,
            querySelector: (selector) => selector === "#screen" ? screen : message,
            createElement: (tag) => {
                const element = new Element(tag);
                elements.push(element);
                return element;
            },
        },
        fetch: (url, options) => url.endsWith("/report") ? Promise.resolve({ok: true})
            : new Promise((resolve, reject) => requests.push({url, options, resolve, reject})),
        setTimeout: (callback, delay) => {
            timers.set(++counter, {callback, delay});
            return counter;
        },
        clearTimeout: (id) => timers.delete(id),
    });
    vm.runInContext(script, runtime);
    const run = (source) => vm.runInContext(source, runtime);
    const respond = async (data, status = 200) => {
        requests.shift().resolve({ok: status === 200, status, json: async () => data});
        await new Promise(setImmediate);
    };
    return {screen, message, body, timers, requests, sockets, elements, run, respond,
        elapse: (milliseconds) => { now += milliseconds; }};
}

test("l’image du QR Wi-Fi suit la minuterie habituelle des images", async () => {
    const h = harness();
    const qr = {...media(4), wifi_qr: true, local_url: "/api/v1/kiosk/local-media/4.png"};
    await h.respond(snapshot(qr, {queue: [qr, a], next_media: a, duration_seconds: 12}));
    assert.equal(h.screen.child.src, qr.local_url);
    h.screen.child.dispatchEvent(new Event("load"));
    const timer = [...h.timers.values()].find((item) => item.delay === 12000);
    assert.ok(timer);
    timer.callback();
    assert.equal(h.requests[0].url, "/api/v1/kiosk/advance");
    await h.respond(snapshot(a));
    assert.equal(h.screen.child.src, a.url);
});

test("à la fin du timer, les affiches existantes glissent et la suivante arrive à droite", async () => {
    const h = harness();
    const first = {...a, fit: "cover", display_format: "4:5"};
    const next = {...c, fit: "stretch", display_format: "16:9"};
    const d = media(4);
    await h.respond(snapshot(first, {queue: [first, next, d], next_media: next}));
    const poster = (position) => h.screen.children.find((frame) => frame.dataset.position === position);
    const center = poster("center");
    const right = poster("right");
    assert.equal(poster("left").children[0].src, d.url);
    assert.equal(right.children[0].src, c.url);
    assert.equal(center.style.get("--poster-ratio"), 4 / 5);
    assert.equal(right.style.get("--poster-ratio"), 16 / 9);
    assert.equal(right.style.get("--player-fit"), "fill");
    h.screen.child.dispatchEvent(new Event("load"));
    h.timers.get(h.run("view.timer")).callback();
    await h.respond(snapshot(next, {queue: [first, next, d], next_media: d}));
    assert.equal(poster("left"), center);
    assert.equal(poster("center"), right);
    assert.equal(poster("right").children[0].src, d.url);
    assert.equal(poster("left").style.get("--player-fit"), "cover");
    assert.equal(poster("center").style.get("--player-fit"), "fill");
    assert.equal(poster("right").style.get("--poster-ratio"), 210 / 297);
    assert.equal(h.screen.children.length, 3);
    assert.equal(poster("left")["aria-hidden"], "true");
    assert.equal(poster("center")["aria-hidden"], undefined);
});

test("une playlist à une seule affiche garde le centre à chaque tour", async () => {
    const h = harness();
    await h.respond(snapshot(a, {queue: [a], next_media: a}));
    const image = h.screen.child;
    image.complete = true;
    image.naturalWidth = 210;
    image.dispatchEvent(new Event("load"));
    h.timers.get(h.run("view.timer")).callback();
    await h.respond(snapshot(a, {queue: [a], next_media: a, playback_id: "2:1"}));
    assert.equal(h.screen.child, image);
    assert.equal(h.screen.children.length, 1);
    assert.ok(h.timers.get(h.run("view.timer")));
});

test("un changement à chaud attend la fin, une commande explicite prend effet", async () => {
    const h = harness();
    await h.respond(snapshot());
    const current = h.screen.child;
    const right = h.screen.children.find((frame) => frame.dataset.position === "right");
    assert.equal(right.children[0].src, "/api/v1/media/2/thumbnail");
    assert.ok(h.elements.every((element) => element.tagName !== "VIDEO"));
    current.dispatchEvent(new Event("load"));
    h.sockets[0].onmessage();
    await h.respond(snapshot(b, {playback_id: "2:2", next_media: c, transition: "slide"}));
    assert.equal(h.screen.child, current);
    assert.equal(h.screen.children.length, 3);

    h.run("advance(view)");
    assert.equal(JSON.parse(h.requests[0].options.body).playback_id, "1:1");
    await h.respond(null, 409);
    await h.respond(snapshot(b, {playback_id: "2:2", next_media: c, transition: "slide", audio: true,
        fit: "stretch", background: "#123456"}));
    const video = h.screen.child;
    assert.equal(video.parentNode, right);
    assert.equal(video.src, b.url);
    assert.equal(current.parentNode.dataset.position, "left");
    assert.equal(video.muted, false);
    assert.equal(video.loop, false);
    assert.equal(right.style.get("--player-fit"), "fill");
    assert.equal(h.body.style.get("--player-background"), "#123456");
    video.dispatchEvent(new Event("playing"));
    assert.equal(h.screen.dataset.transition, "slide");

    h.sockets[0].onmessage();
    await h.respond(snapshot(c, {command_revision: 1, next_media: a}));
    assert.equal(h.screen.child.src, c.url);
    assert.ok(video.reset && video.paused && video.src === undefined);
    assert.equal(right.dataset.position, "left");
    assert.equal(right.children.length, 1);
});

test("l’API indisponible laisse tourner la dernière file et le polling permet la reprise", async () => {
    const h = harness();
    await h.respond(snapshot(a, {duration_seconds: 4}));
    h.screen.child.dispatchEvent(new Event("load"));
    assert.ok([...h.timers.values()].some((timer) => timer.delay === 4000));
    h.run("advance(view)");
    h.requests.shift().reject(new Error("API indisponible"));
    await new Promise(setImmediate);
    assert.equal(h.screen.child.src, b.url);
    h.requests.shift().reject(new Error("API toujours indisponible"));
    await new Promise(setImmediate);
    assert.ok([...h.timers.values()].some((timer) => timer.delay === 15000));
    h.screen.child.dispatchEvent(new Event("ended"));
    assert.equal(h.screen.child.src, c.url);
    assert.equal(h.requests.length, 0);
    h.run("refresh()");
    await h.respond(snapshot(a));
    assert.equal(h.screen.child.src, c.url);
    h.run("advance(view)");
    await h.respond(snapshot(b));
    assert.equal(h.screen.child.src, b.url);
});

test("un média illisible est sauté et le lecteur affiche un écran d’attente si la file est vide", async () => {
    const h = harness();
    await h.respond(snapshot());
    h.screen.child.dispatchEvent(new Event("error"));
    const skip = [...h.timers.values()].find((timer) => timer.delay === 1000);
    assert.ok(skip);
    skip.callback();
    await h.respond({media: null, queue: [], next_media: null, status: "idle", transport: "playing",
        playback_id: null, command_revision: 0});
    assert.equal(h.message.textContent, "Aucun média à diffuser.");
    assert.equal(h.run("view"), null);
});

test("un kiosque lancé pendant une panne de l’API diffuse les originaux locaux", async () => {
    const h = harness();
    await h.respond(null, 502);
    assert.equal(h.requests[0].url, "/api/v1/kiosk/fallback");
    const localImage = {...a, local_url: "/api/v1/kiosk/local-media/1.jpg"};
    const localVideo = {...b, local_url: "/api/v1/kiosk/local-media/2.mp4"};
    await h.respond(snapshot(localImage, {queue: [localImage, localVideo], next_media: localVideo}));
    assert.equal(h.screen.child.src, localImage.local_url);
    h.run("advance(view)");
    assert.equal(h.screen.child.src, localVideo.local_url);
    assert.equal(h.requests.length, 0);

    h.run("refresh()");
    await h.respond(snapshot(localImage, {queue: [localImage, localVideo], command_revision: 21}));
    assert.equal(h.screen.child.src, localVideo.local_url);
    assert.equal(h.sockets.length, 1);
});

test("une panne d’API exclut les entrées datées à la prochaine transition", async () => {
    const h = harness();
    const scheduled = {...b, scheduled: true};
    await h.respond(snapshot(a, {queue: [a, scheduled, c], next_media: scheduled}));
    h.run("advance(view)");
    await h.respond(null, 503);
    assert.equal(h.screen.child.src, c.url);
});

test("une vidéo figée sans événement d’erreur est ignorée", async () => {
    const h = harness();
    await h.respond(snapshot(b, {next_media: c}));
    const video = h.screen.child;
    video.dispatchEvent(new Event("playing"));
    const stallTimer = h.timers.get(h.run("view.watchdog"));
    h.elapse(stallTimer.delay);
    stallTimer.callback();
    assert.ok(video.parentNode.hidden && video.paused);
    const skipTimer = h.timers.get(h.run("view.timer"));
    skipTimer.callback();
    await h.respond(snapshot(c));
    assert.equal(h.screen.child.src, c.url);
});

test("une fermeture de WebSocket déclenche une resynchronisation et un délai de reconnexion", async () => {
    const h = harness();
    await h.respond(snapshot());
    h.sockets[0].onclose();
    await h.respond(snapshot());
    assert.equal(h.sockets.length, 1);
    assert.ok([...h.timers.values()].some((timer) => timer.delay === 5000));
    assert.ok([...h.timers.values()].some((timer) => timer.delay === 15000));
});

test("le volume, le masque noir et l’orientation changent sans recharger le média", async () => {
    const h = harness();
    await h.respond(snapshot(b, {audio: true, volume: 100, orientation: "auto"}));
    const current = h.screen.child;
    current.dispatchEvent(new Event("playing"));
    h.sockets[0].onmessage();
    await h.respond(snapshot(b, {audio: true, volume: 35, orientation: "portrait", blackout: true,
        blackout_until: new Date(Date.now() + 60000).toISOString()}));
    assert.equal(h.screen.child, current);
    assert.equal(current.volume, 0.35);
    assert.equal(current.muted, true);
    assert.equal(h.body.dataset.orientation, "portrait");
    assert.equal(h.body.dataset.blackout, "true");
    h.sockets[0].onmessage();
    await h.respond(snapshot(b, {audio: true, volume: 35, orientation: "portrait", blackout: false}));
    assert.equal(h.screen.child, current);
    assert.equal(current.muted, false);
    assert.equal(h.body.dataset.blackout, "false");
});
