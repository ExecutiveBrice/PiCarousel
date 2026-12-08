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
    const listeners = new Map();
    const stub = () => ({
        textContent: "",
        classList: {toggle() {}},
        handlers: {},
        addEventListener(type, handler) { this.handlers[type] = handler; },
    });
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
            addEventListener(type, handler) { listeners.set(type, handler); },
        },
    });
    vm.runInContext(script, runtime);
    return {context: runtime, storage, listeners, run: (code) => vm.runInContext(code, runtime)};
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

test("l’API répond sans clé et conserve le détail des erreurs", async () => {
    const h = harness();
    h.context.fetch = async (url, options) => {
        assert.equal(url, "/api/v1/media");
        assert.equal(options.headers, undefined);
        return {ok: false, status: 409, json: async () => ({detail: "Média déjà présent."})};
    };
    await assert.rejects(h.run(`api("/media")`),
        /Média déjà présent/);
    assert.equal(h.storage.size, 0);
    assert.equal(h.run('problem(422, {detail: [{msg: "Durée invalide."}]}).message'), "Durée invalide.");
});

test("le tableau de bord se charge automatiquement", () => {
    const h = harness();
    h.run(`
        var opened;
        var checks = 0;
        openTab = (name) => { opened = name; return Promise.resolve(); };
        checkForUpdate = () => { checks += 1; };
    `);
    h.listeners.get("DOMContentLoaded")();
    assert.equal(h.run("opened"), "dashboard");
    assert.equal(h.run("checks"), 1);
    assert.doesNotMatch(html, /id="(?:login-form|logout|keys-form)"/);
});

test("le pictogramme reste masqué si la version est à jour ou si GitHub est inaccessible", async () => {
    const h = harness();
    const notice = h.run('$("update-notice")');
    assert.match(html, /id="update-notice"[^>]+hidden/);
    notice.hidden = true;
    h.context.fetch = async () => ({ok: true, json: async () => ({update_available: false})});
    await h.run("checkForUpdate()");
    assert.equal(notice.hidden, true);
    h.context.fetch = async () => { throw new Error("Hors ligne"); };
    await h.run("checkForUpdate()");
    assert.equal(notice.hidden, true);
});

test("les choix de cadrage modifient seulement l’entrée sélectionnée", () => {
    const h = harness();
    h.context.document.createElement = () => ({
        children: [],
        append(node) { this.children.push(node); },
        addEventListener(type, handler) { this[type] = handler; },
    });
    h.run(`
        const first = {fit: "contain", display_format: "a4-portrait"};
        const second = {...first};
        const fit = entrySelect(first, "fit", "Ajustement", mediaFits).children[0];
        const format = entrySelect(first, "display_format", "Format d’affichage", imageFormats).children[0];
        fit.value = "cover";
        fit.change();
        format.value = "4:5";
        format.change();
    `);
    assert.equal(h.run("first.fit"), "cover");
    assert.equal(h.run("first.display_format"), "4:5");
    assert.equal(h.run("second.fit"), "contain");
    assert.equal(h.run("second.display_format"), "a4-portrait");
    assert.equal(h.run('format.children.find((option) => option.value === "4:5").textContent'), "Instagram (4:5)");
});

test("la mise à jour désactive le bouton jusqu'au retour du Pi", () => {
    const h = harness();
    const button = h.run('$("update-start")');
    const info = h.run('$("update-info")');
    h.run('renderUpdate({phase: "rebooting"})');
    assert.equal(button.disabled, true);
    assert.match(info.textContent, /redémarre/);
    h.run('renderUpdate({phase: "updated"})');
    assert.equal(button.disabled, false);
    assert.match(info.textContent, /redémarré/);
    h.run('renderUpdate({phase: "failed", error: "verify"})');
    assert.match(info.textContent, /signature/);
    h.run('renderUpdate({phase: "unconfigured"})');
    assert.equal(button.disabled, true);
});

test("le fichier sélectionné est envoyé directement au Pi", async () => {
    const h = harness();
    const file = new Blob(["paquet signé"]);
    h.context.packageFile = file;
    h.context.fetch = async (url, options) => {
        assert.equal(url, "/api/v1/system/update");
        assert.equal(options.method, "POST");
        assert.equal(options.headers["Content-Type"], "application/octet-stream");
        assert.equal(options.body, file);
        return {ok: true, status: 202, json: async () => ({phase: "verifying"})};
    };
    const result = await h.run('api("/system/update", {method: "POST", file: packageFile})');
    assert.equal(result.phase, "verifying");
});

test("le bouton GitHub envoie le Wi-Fi et bloque les deux opérations pendant le téléchargement", async () => {
    const h = harness();
    h.context.window = {confirm: () => true};
    h.context.fetch = async (url, options) => {
        assert.equal(url, "/api/v1/system/update/online");
        assert.equal(options.method, "POST");
        assert.deepEqual(JSON.parse(options.body), {ssid: "Box maison", password: "mot de passe"});
        return {ok: true, status: 202, json: async () => ({phase: "checking"})};
    };
    await h.run(`
        $("update-wifi-ssid").value = "Box maison";
        $("update-wifi-password").value = "mot de passe";
        $("update-online-form").handlers.submit({preventDefault() {}});
    `);
    assert.equal(h.run('$("update-wifi-password").value'), "");
    h.run('renderUpdate({phase: "downloading"})');
    assert.equal(h.run('$("update-online-start").disabled'), true);
    assert.equal(h.run('$("update-start").disabled'), true);
    h.run('renderUpdate({phase: "failed", error: "network"})');
    assert.equal(h.run('$("update-online-start").disabled'), false);
    assert.match(h.run('$("update-info").textContent'), /Wi-Fi Internet/);
});

test("l’aperçu du QR Wi-Fi utilise directement la miniature", () => {
    const h = harness();
    const src = h.run(`(() => {
        const image = {dataset: {}};
        setPreview(image, "/api/v1/media/12/thumbnail");
        return image.src;
    })()`);
    assert.equal(src, "/api/v1/media/12/thumbnail");
});

test("les ressources et le viewport de l’administration sont locaux", () => {
    assert.match(html, /name="viewport" content="width=device-width, initial-scale=1"/);
    const resources = [...html.matchAll(/(?:href|src)="(\/assets\/[^"]+)"/g)].map((match) => match[1]);
    assert.deepEqual(resources, ["/assets/icon.svg", "/assets/admin.css", "/assets/admin.js"]);
    assert.deepEqual([...html.matchAll(/(?:src|href)="(https?:[^"]+)"/g)].map((match) => match[1]),
        ["https://github.com/ExecutiveBrice/PiCarousel/releases"]);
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
