const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const script = fs.readFileSync(path.join(__dirname, "../src/picarousel/web/admin-worker.js"), "utf8");

test("l'ancien service worker efface ses caches et se désinscrit", async () => {
    const listeners = new Map();
    const names = new Set(["picarousel-admin-v1", "picarousel-admin-v2", "autre-application"]);
    let skippedWaiting = false;
    let unregistered = false;
    vm.runInNewContext(script, {
        self: {
            addEventListener: (name, handler) => listeners.set(name, handler),
            skipWaiting: async () => { skippedWaiting = true; },
            registration: {unregister: async () => { unregistered = true; }},
        },
        caches: {
            keys: async () => [...names],
            delete: async (name) => names.delete(name),
        },
    });

    for (const name of ["install", "activate"]) {
        let work;
        listeners.get(name)({waitUntil: (promise) => { work = promise; }});
        assert.ok(work);
        await work;
    }

    assert.equal(skippedWaiting, true);
    assert.equal(unregistered, true);
    assert.deepEqual([...names], ["autre-application"]);
    assert.equal(listeners.has("fetch"), false);
});
