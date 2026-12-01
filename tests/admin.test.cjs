const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const test = require("node:test");
const vm = require("node:vm");

const web = path.join(__dirname, "../src/picarousel/web");
const css = fs.readFileSync(path.join(web, "assets/admin.css"), "utf8");
const html = fs.readFileSync(path.join(web, "admin.html"), "utf8");
const script = fs.readFileSync(path.join(web, "assets/admin.js"), "utf8");

function harness() {
    const elements = new Map();
    const storage = new Map();
    const stub = () => ({textContent: "", addEventListener() {}});
    const runtime = vm.createContext({
        AbortController, DOMException, setTimeout, clearTimeout,
        localStorage: {getItem: (key) => storage.get(key), setItem: (key, value) => storage.set(key, value)},
        document: {
            documentElement: {dataset: {}},
            getElementById(id) {
                if (!elements.has(id)) elements.set(id, stub());
                return elements.get(id);
            },
            querySelectorAll: () => [],
            addEventListener() {},
        },
    });
    vm.runInContext(script, runtime);
    return {context: runtime, storage, run: (code) => vm.runInContext(code, runtime)};
}

test("les lots d’import respectent le nombre et la taille configurés", () => {
    const h = harness();
    const result = h.run(`rules.maxBatch = 10; rules.maxFile = 8; rules.maxCount = 2;
        uploadPlan([{name:"a",size:5},{name:"b",size:5},{name:"c",size:1},
        {name:"grand",size:9},{name:"d",size:2},{name:"e",size:1}])`);
    assert.deepEqual(JSON.parse(JSON.stringify(result.groups.map((group) => group.map((file) => file.name)))),
        [["a", "b"], ["c", "d"], ["e"]]);
    assert.match(result.errors[0], /grand/);
    assert.equal(result.totalBytes, 14);
});

test("l’API conserve la clé en mémoire et privilégie le détail des erreurs", async () => {
    const h = harness();
    h.context.fetch = async (url, options) => {
        assert.equal(url, "/api/v1/media");
        assert.equal(options.headers["X-API-Key"], "test-key");
        return {ok: false, status: 409, json: async () => ({detail: "Média déjà présent."})};
    };
    await assert.rejects(h.run(`api("/media", {connection: {key:"test-key", controller: new AbortController()}})`),
        /Média déjà présent/);
    assert.equal(h.storage.size, 0);
    assert.equal(h.run('problem(422, {detail: [{msg: "Durée invalide."}]}).message'), "Durée invalide.");
});

test("l’aperçu du QR Wi-Fi récupère la miniature avec la clé de la session", async () => {
    const h = harness();
    const thumbnail = "/api/v1/media/12/thumbnail";
    const blob = new Blob(["preview"]);
    let freed = false;
    h.context.URL = {
        createObjectURL(content) {
            assert.equal(content, blob);
            return "blob:preview";
        },
        revokeObjectURL(url) {
            assert.equal(url, "blob:preview");
            freed = true;
        },
    };
    h.context.fetch = async (url, options) => {
        assert.equal(url, thumbnail);
        assert.equal(options.headers["X-API-Key"], "main-key");
        return {ok: true, status: 200, blob: async () => blob};
    };
    const src = await h.run(`(async () => {
        session = {key: "main-key", controller: new AbortController()};
        const image = {dataset: {}, isConnected: true, removeAttribute() {}, async decode() {}};
        await setPreview(image, ${JSON.stringify(thumbnail)}, true);
        return image.src;
    })()`);
    assert.equal(src, "blob:preview");
    assert.ok(freed);
});

test("les ressources et le viewport de l’administration sont locaux", () => {
    assert.match(html, /name="viewport" content="width=device-width, initial-scale=1"/);
    const resources = [...html.matchAll(/(?:href|src)="(\/assets\/[^"]+)"/g)].map((match) => match[1]);
    assert.deepEqual(resources, ["/assets/icon.svg", "/assets/admin-icon-192.png",
        "/assets/admin.webmanifest", "/assets/admin.css", "/assets/admin.js", "/assets/admin-install.js"]);
    assert.doesNotMatch(html, /(?:src|href)="https?:/);
    assert.deepEqual([...html.matchAll(/data-tab="(\w+)"/g)].map((match) => match[1]),
        ["dashboard", "library", "playlists", "remote", "settings"]);
});

for (const [width, columns, sidebar] of [[320, 1, false], [390, 1, false], [768, 2, false], [1440, 2, true]]) {
    test(`les seuils CSS pour ${width} px sélectionnent la disposition prévue`, () => {
        const part = css.split("@media (min-width: ");
        const applied = part.slice(1).filter((block) => width >= parseFloat(block) * 16).join("\n");
        assert.equal(/\.form-grid \{ grid-template-columns: repeat\(2,/.test(applied) ? 2 : 1, columns);
        assert.equal(/\.workspace \{ display: grid; grid-template-columns: 12.5rem/.test(applied), sidebar);
        assert.match(css, /button, \.button, input, select \{[^}]*min-height: 44px/);
        assert.match(css, /minmax\(min\(100%, 13rem\), 1fr\)/);
    });
}
