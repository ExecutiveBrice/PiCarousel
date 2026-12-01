const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../src/picarousel/web/admin-worker.js"), "utf8");
const installScript = fs.readFileSync(path.join(__dirname, "../src/picarousel/web/assets/admin-install.js"), "utf8");

test("l'installation est proposée quand le navigateur fournit son invite", async () => {
    const listeners = new Map();
    const button = {hidden: true, addEventListener: (name, listener) => listeners.set(name, listener)};
    let registration;
    const environment = {
        window: {isSecureContext: false, addEventListener: (name, listener) => listeners.set(name, listener)},
        document: {getElementById: () => button},
        navigator: {serviceWorker: {register: async (url) => { registration = url; }}},
    };
    vm.runInNewContext(installScript, environment);
    assert.equal(registration, undefined);
    environment.window.isSecureContext = true;
    vm.runInNewContext(installScript, environment);
    assert.equal(registration, "/admin-worker.js");
    assert.equal(button.hidden, true);

    let prompted = 0;
    let prevented = false;
    listeners.get("beforeinstallprompt")({
        preventDefault: () => { prevented = true; },
        prompt: async () => { prompted++; },
    });
    assert.equal(prevented, true);
    assert.equal(button.hidden, false);
    await listeners.get("click")();
    assert.equal(prompted, 1);
    assert.equal(button.hidden, true);
});

test("le service worker sert le secours sans intercepter les données ni le kiosque", async () => {
    const origin = "https://192.168.4.1";
    const listeners = new Map();
    const entries = new Map();
    const cache = {
        async addAll(requests) {
            for (const request of requests) entries.set(new URL(request.url).pathname, new Response(request.url));
        },
        async match(pathname) { return entries.get(pathname); },
    };
    let online = true;
    vm.runInNewContext(script, {
        URL, Response,
        Request: class extends Request {
            constructor(pathname, options) { super(new URL(pathname, origin), options); }
        },
        self: {location: {origin}, addEventListener: (name, listener) => listeners.set(name, listener)},
        caches: {open: async () => cache},
        fetch: async () => {
            if (!online) throw new TypeError("Connexion perdue");
            return new Response("Administration");
        },
    });

    let pending;
    listeners.get("install")({waitUntil: (promise) => { pending = promise; }});
    await pending;
    assert.deepEqual([...entries.keys()], ["/admin-offline", "/assets/admin.css"]);

    function request(pathname, options = {}) {
        let response;
        listeners.get("fetch")({
            request: {url: new URL(pathname, origin).href, method: "GET", mode: "navigate", ...options},
            respondWith: (promise) => { response = promise; },
        });
        return response;
    }

    assert.equal(await (await request("/")).text(), "Administration");
    online = false;
    assert.equal(await request("/"), entries.get("/admin-offline"));
    assert.equal(await request("/assets/admin.css", {mode: "no-cors", destination: "style"}),
        entries.get("/assets/admin.css"));
    for (const pathname of ["/player", "/api/v1/media", "/api/v1/media/1/thumbnail", "/assets/admin.js"]) {
        assert.equal(request(pathname), undefined);
    }
    assert.equal(request("/", {method: "POST"}), undefined);
    assert.equal(request("https://other.invalid/"), undefined);
    online = true;
    assert.equal(await (await request("/")).text(), "Administration");
});
