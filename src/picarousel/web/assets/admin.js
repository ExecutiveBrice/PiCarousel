"use strict";

const $ = (id) => document.getElementById(id);
const selectAll = (selector) => [...document.querySelectorAll(selector)];
function text(id, value) {
    const node = $(id);
    if (node.textContent !== value) {
        node.textContent = value;
    }
}
const rules = {maxFile: 128 * 1024 ** 2, maxBatch: 256 * 1024 ** 2, maxCount: 8};
const states = {playing: "Diffusion en cours", paused: "En pause", idle: "En attente"};
const mediaFits = {
    contain: "Afficher en entier",
    cover: "Remplir (recadrer)",
    stretch: "Étirer",
};
const imageFormats = {
    "a4-portrait": "A4 portrait",
    "a4-landscape": "A4 paysage",
    "16:9": "16:9 paysage",
    "4:5": "Instagram (4:5)",
    "1:1": "Carré (1:1)",
    "9:16": "Story (9:16)",
    "4:3": "4:3 paysage",
};
let tab = "dashboard";
let library = [];
let playlists = [];
let draft = null;
let dragIndex = null;
let polling = false;
let refreshTimer;
let volumeDirty = false;
let hotspotStatus = null;
let hotspotTimer;
let hotspotRefreshing = false;
let hotspotQR = null;
let updateTimer;
let updateRefreshing = false;
let updatePending = false;
let updateSending = false;
let updateLastContact = 0;

function el(tag, value = "", className = "") {
    const node = document.createElement(tag);
    node.textContent = value;
    node.className = className;
    return node;
}

function feedback(message = "", error = false) {
    text("feedback", message);
    $("feedback").classList.toggle("error", error);
    if (error) {
        $("feedback").scrollIntoView({block: "nearest"});
    }
}

function problem(status, body) {
    const detail = body?.detail;
    const message = (Array.isArray(detail) ? detail.map((item) => item.msg).join(" ") : detail)
        || "Le Raspberry Pi n’a pas pu traiter la demande.";
    return Object.assign(new Error(message), {status});
}

async function api(path, {method = "GET", data, blob = false, file} = {}) {
    const request = new AbortController();
    const timeout = setTimeout(() => request.abort(new DOMException("Délai dépassé.", "TimeoutError")),
        file ? 1812000 : 12000);
    try {
        const response = await fetch("/api/v1" + path, {
            method, cache: "no-store", signal: request.signal,
            headers: file ? {"Content-Type": "application/octet-stream"}
                : data === undefined ? undefined : {"Content-Type": "application/json"},
            body: file ?? (data === undefined ? undefined : JSON.stringify(data)),
        });
        if (!response.ok) {
            throw problem(response.status, await response.json().catch(() => null));
        }
        return response.status === 204 ? null : blob ? await response.blob() : await response.json();
    } finally {
        clearTimeout(timeout);
    }
}

function onError(error) {
    if (error.name !== "AbortError") {
        const detail = error.name === "TimeoutError" ? "Le Raspberry Pi met trop de temps à répondre."
            : error instanceof TypeError ? "Connexion interrompue. Vérifiez le Wi-Fi du Raspberry Pi." : error.message;
        feedback(detail, true);
    }
}

function setPreview(image, source) {
    image.dataset.source = source ?? "";
    if (source) {
        image.src = source;
    } else {
        image.removeAttribute("src");
    }
}

function button(label, handler, className = "secondary") {
    const node = el("button", label, className);
    node.type = "button";
    node.addEventListener("click", () => perform(node, handler));
    return node;
}

async function perform(node, action) {
    if (node?.disabled) {
        return;
    }
    if (node) {
        node.disabled = true;
    }
    feedback();
    try {
        await action();
    } catch (error) {
        onError(error);
    } finally {
        if (node) {
            node.disabled = node.id === "hotspot-save" &&
                (!hotspotStatus?.manageable || Boolean(hotspotStatus.trial_id));
        }
    }
}

function bindForm(id, action) {
    $(id).addEventListener("submit", (event) => {
        event.preventDefault();
        perform(event.submitter, action);
    });
}

try {
    const theme = localStorage.getItem("picarousel-theme");
    if (theme === "light" || theme === "dark") {
        $("theme").value = theme;
        document.documentElement.dataset.theme = theme;
    }
} catch { /* Le thème système reste disponible. */ }

$("theme").addEventListener("change", (event) => {
    const theme = event.target.value;
    if (theme === "auto") {
        delete document.documentElement.dataset.theme;
    } else {
        document.documentElement.dataset.theme = theme;
    }
    try {
        localStorage.setItem("picarousel-theme", theme);
    } catch { /* Le thème s’applique à la page même sans stockage. */ }
});

async function openTab(name) {
    tab = name;
    clearTimeout(refreshTimer);
    clearTimeout(hotspotTimer);
    clearTimeout(updateTimer);
    if (name !== "settings") hideHotspotQR();
    for (const panel of selectAll(".tab-panel")) {
        panel.hidden = panel.id !== name;
    }
    for (const nav of selectAll("[data-tab]")) {
        if (nav.dataset.tab === name) {
            nav.setAttribute("aria-current", "page");
        } else {
            nav.removeAttribute("aria-current");
        }
    }
    feedback();
    if (name === "dashboard" || name === "remote") {
        refreshPlayer();
    }
    if (name === "dashboard" || name === "playlists") {
        await loadPlaylists();
    }
    if (["dashboard", "library", "playlists", "remote"].includes(name)) {
        await loadMedia();
    }
    if (name === "settings") {
        await Promise.all([loadSettings(), refreshUpdate()]);
    }
}

for (const node of selectAll("[data-tab], [data-go]")) {
    node.addEventListener("click", () => openTab(node.dataset.tab ?? node.dataset.go).catch(onError));
}

function liveTab() {
    return !document.hidden && ["dashboard", "remote"].includes(tab);
}

async function refreshPlayer() {
    clearTimeout(refreshTimer);
    if (!liveTab() || polling) {
        return;
    }
    polling = true;
    try {
        const state = await api("/player/state");
        renderPlayer(state);
        if (tab === "dashboard") {
            const [system, disk] = await Promise.all([api("/system/status"), api("/media/disk")]);
            applySystem(system);
            text("disk-free", bytes(disk.free_bytes));
        }
    } catch (error) {
        text("player-state", "État non actualisé");
        text("remote-state", "État non actualisé");
        onError(error);
    } finally {
        polling = false;
        if (liveTab()) {
            refreshTimer = setTimeout(refreshPlayer, 5000);
        }
    }
}

document.addEventListener("visibilitychange", () => {
    if (liveTab()) {
        refreshPlayer();
    } else {
        clearTimeout(refreshTimer);
    }
});

const number = new Intl.NumberFormat("fr-FR", {maximumFractionDigits: 1});

function bytes(value) {
    if (value == null) {
        return "—";
    }
    const exponent = value >= 1024 ** 3 ? 3 : value >= 1024 ** 2 ? 2 : value >= 1024 ? 1 : 0;
    return `${number.format(value / 1024 ** exponent)} ${["o", "Kio", "Mio", "Gio"][exponent]}`;
}

function duration(value) {
    const seconds = Math.floor(value);
    const parts = [[86400, "j"], [3600, "h"], [60, "min"], [1, "s"]];
    return parts.filter(([unit]) => seconds >= unit).map(([unit, label], index) => {
        const modulus = index === 0 ? Infinity : label === "h" ? 24 : 60;
        return `${Math.floor(seconds / unit) % modulus} ${label}`;
    }).slice(0, 3).join(" ") || "0 s";
}

function applySystem(system) {
    rules.maxFile = system.max_file_bytes;
    rules.maxBatch = system.max_batch_bytes;
    text("temperature", system.temperature_c == null ? "—" : `${number.format(system.temperature_c)} °C`);
    text("cpu", system.cpu_percent == null ? "—" : `${number.format(system.cpu_percent)} %`);
    text("memory", system.memory_percent == null ? "—" : `${number.format(system.memory_percent)} %`);
    text("uptime", system.uptime_seconds == null ? "—" : duration(system.uptime_seconds));
}

let playerState;
function renderPlayer(state) {
    playerState = state;
    const screen = state.displayed;
    const description = screen ? screen.blackout ? "Écran noir" : states[screen.status]
        : state.blackout ? "Écran noir demandé" : states[state.status] || "Indisponible";
    const media = screen ? screen.media : state.media;
    const current = media?.name ?? "Aucun média";
    text("player-state", description);
    text("remote-state", description);
    text("current-media", current);
    text("remote-media", current);
    const playlist = playlists.find((item) => item.id === state.playlist_id)?.name;
    text("active-playlist", [playlist, !screen && "Affichage non confirmé"].filter(Boolean).join(" · "));
    text("active-count", String(state.queue.length));
    const known = state.queue.every((item) => item.duration_seconds != null);
    text("cycle", known ? duration(state.queue.reduce((sum, item) => sum + item.duration_seconds, 0)) : "Indéterminée");
    if (!volumeDirty) {
        $("volume").value = state.volume;
        text("volume-value", `${state.volume} %`);
    }
    const item = library.find((entry) => entry.id === media?.id);
    const source = (screen?.blackout ?? state.blackout) ? null
        : item?.thumbnail_url ?? (media?.kind === "image" ? media.url : null);
    const img = $("current-preview");
    if (img.dataset.source !== (source ?? "")) setPreview(img, source);
    img.hidden = !source;
    $("preview-placeholder").hidden = Boolean(source);
}

$("current-preview").addEventListener("error", () => {
    $("current-preview").hidden = true;
    $("preview-placeholder").hidden = false;
});

function mediaOptions(select, items) {
    const previous = select.value;
    select.replaceChildren(el("option", items.length ? "Choisir un média" : "Aucun média disponible"));
    select.firstChild.value = "";
    for (const item of items) {
        const option = el("option", item.name);
        option.value = String(item.id);
        select.append(option);
    }
    select.value = items.some((item) => String(item.id) === previous) ? previous : "";
}

async function loadMedia() {
    const items = [];
    for (let offset = 0; ; offset += 500) {
        const page = await api(`/media?limit=500&offset=${offset}`);
        items.push(...page);
        if (page.length < 500) {
            break;
        }
    }
    library = items;
    renderLibrary();
    mediaOptions($("priority-media"), items);
    if (draft) {
        renderEditorItems();
    }
    if (playerState) {
        renderPlayer(playerState);
    }
}

function renderLibrary() {
    const term = $("search").value.trim().toLocaleLowerCase("fr");
    const kind = $("filter").value;
    const visible = library.filter((item) => (!kind || item.kind === kind) && item.name.toLocaleLowerCase("fr").includes(term));
    const cards = visible.map((item) => {
        const card = el("article", "", "panel media-card");
        const preview = el("div", item.kind === "video" ? "Vidéo" : "Image", "thumbnail");
        if (item.thumbnail_url) {
            const image = el("img");
            image.alt = "";
            image.loading = "lazy";
            image.addEventListener("error", () => {
                preview.textContent = "Aucun aperçu";
            }, {once: true});
            preview.replaceChildren(image);
            setPreview(image, item.thumbnail_url);
        }
        const body = el("div", "", "panel-body");
        const actions = el("div", "", "actions");
        actions.append(button("Diffuser", () => priority(item.id)), button("Supprimer", async () => {
            if (confirm(`Supprimer « ${item.name} » ?`)) {
                await api(`/media/${item.id}`, {method: "DELETE"});
                await loadMedia();
                feedback("Média supprimé.");
            }
        }, "danger"));
        body.append(el("h2", item.name), el("p", `${item.format.toUpperCase()} · ${bytes(item.size_bytes)}`, "muted"), actions);
        card.append(preview, body);
        return card;
    });
    $("media-items").replaceChildren(...(cards.length ? cards : [el("p", "Aucun média trouvé.", "muted")]));
}

$("search").addEventListener("input", renderLibrary);
$("filter").addEventListener("change", renderLibrary);

function uploadBatch(files, progress) {
    return new Promise((resolve, reject) => {
        const xhr = new XMLHttpRequest();
        const data = new FormData();
        for (const file of files) {
            data.append("files", file);
        }
        xhr.upload.onprogress = (event) => {
            if (event.lengthComputable) {
                progress(event.loaded / event.total);
            }
        };
        xhr.upload.onload = () => progress(1);
        xhr.onload = () => {
            if (xhr.status === 201) {
                resolve(xhr.response);
            } else {
                reject(problem(xhr.status, xhr.response));
            }
        };
        xhr.onerror = () => reject(new Error("Le transfert a été interrompu."));
        xhr.onabort = () => reject(new DOMException("Transfert annulé.", "AbortError"));
        xhr.open("POST", "/api/v1/media");
        xhr.responseType = "json";
        xhr.send(data);
    });
}

function uploadPlan(files) {
    const valid = files.filter((file) => file.size <= Math.min(rules.maxFile, rules.maxBatch));
    const errors = files.filter((file) => file.size > Math.min(rules.maxFile, rules.maxBatch)).map((file) => `${file.name} dépasse la taille maximale.`);
    const groups = [];
    let group = [];
    let groupBytes = 0;
    for (const file of valid) {
        if (group.length === rules.maxCount || groupBytes + file.size > rules.maxBatch) {
            groups.push(group);
            group = [];
            groupBytes = 0;
        }
        group.push(file);
        groupBytes += file.size;
    }
    if (group.length) {
        groups.push(group);
    }
    return {groups, errors, totalBytes: valid.reduce((sum, file) => sum + file.size, 0)};
}

let importing = false;
async function upload(files) {
    if (importing || !files.length) {
        return;
    }
    importing = true;
    const {groups, errors, totalBytes} = uploadPlan(files);
    let processed = 0;
    let imported = 0;
    $("upload-report").hidden = false;
    $("upload-files").disabled = true;
    $("upload-progress").value = 0;
    async function send(batch) {
        const batchBytes = batch.reduce((sum, file) => sum + file.size, 0);
        try {
            const response = await uploadBatch(batch, (fraction) => {
                $("upload-progress").value = totalBytes ? (processed + fraction * batchBytes) / totalBytes * 100 : 0;
                text("upload-status", fraction === 1 ? "Validation des fichiers sur le Pi…" : "Transfert en cours…");
            });
            imported += response.length;
        } catch (error) {
            if (batch.length > 1 && [409, 415].includes(error.status)) {
                for (const file of batch) {
                    await send([file]);
                }
                return;
            }
            if (error.name !== "AbortError") {
                errors.push(`${batch.map((file) => file.name).join(", ")} · ${error.message}`);
            }
        }
        processed += batchBytes;
    }
    try {
        for (const batch of groups) {
            await send(batch);
        }
        $("upload-progress").value = 100;
        text("upload-status", `${imported} média(s) importé(s)`);
        await loadMedia();
        feedback(errors.length ? errors.join(" ") : "Import terminé.", errors.length > 0);
    } finally {
        importing = false;
        $("upload-files").disabled = false;
    }
}

$("upload-files").addEventListener("change", (event) => {
    const files = [...event.target.files];
    event.target.value = "";
    upload(files).catch(onError);
});

for (const type of ["dragover", "dragleave", "drop"]) {
    $("drop-zone").addEventListener(type, (event) => {
        event.preventDefault();
        $("drop-zone").toggleAttribute("data-dragging", type === "dragover");
        if (type === "drop") {
            upload([...event.dataTransfer.files]).catch(onError);
        }
    });
}

async function loadPlaylists() {
    const items = await api("/playlists");
    playlists = items;
    const cards = items.map((item) => {
        const card = el("article", "", "panel playlist-card");
        const actions = el("div", "", "actions");
        actions.append(button("Modifier", () => openEditor(item.id)), button("Dupliquer", () => openEditor(item.id, true)));
        if (!item.active) {
            actions.append(button("Activer", async () => {
                await api(`/playlists/${item.id}/activate`, {method: "POST"});
                await loadPlaylists();
                feedback("Playlist sélectionnée pour la prochaine transition.");
            }), button("Supprimer", async () => {
                if (confirm(`Supprimer la playlist « ${item.name} » ?`)) {
                    await api(`/playlists/${item.id}`, {method: "DELETE"});
                    if (draft?.id === item.id) {
                        closeEditor();
                    }
                    await loadPlaylists();
                    feedback("Playlist supprimée.");
                }
            }, "danger"));
        }
        card.append(el("h2", item.name), el("p", item.active ? "Playlist active" : "Inactive", "muted"), actions);
        return card;
    });
    $("playlist-items").replaceChildren(...cards);
    if (playerState) {
        renderPlayer(playerState);
    }
}

async function openEditor(id, duplicate = false) {
    const details = id ? await api(`/playlists/${id}`) : null;
    const defaults = details ? null : await api("/settings/display");
    draft = {
        id: duplicate ? null : id,
        editRevision: details?.edit_revision,
        items: details?.items.map((item) => ({...item})) ?? [],
    };
    const fields = $("playlist-editor").elements;
    fields.name.value = duplicate ? `${details.name.slice(0, 112)} (copie)` : details?.name ?? "";
    fields.mode.value = details?.mode ?? "sequential";
    fields.transition.value = details?.transition ?? defaults?.transition ?? "";
    fields.background.value = details?.background ?? "#000000";
    fields.audio.checked = details?.audio ?? false;
    $("playlist-editor").hidden = false;
    text("editor-title", duplicate ? "Dupliquer la playlist" : id ? "Modifier la playlist" : "Créer une playlist");
    renderEditorItems();
    fields.name.focus();
}

function closeEditor() {
    draft = null;
    $("playlist-editor").hidden = true;
}

$("new-playlist").addEventListener("click", (event) => perform(event.currentTarget, () => openEditor()));
$("cancel-editor").addEventListener("click", closeEditor);

function localTime(value) {
    if (!value) {
        return "";
    }
    const date = new Date(value);
    return new Date(date.getTime() - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
}

function field(title, input) {
    const label = el("label", title);
    label.append(input);
    return label;
}

function entrySelect(item, key, title, choices) {
    const select = el("select");
    for (const [value, label] of Object.entries(choices)) {
        const option = el("option", label);
        option.value = value;
        select.append(option);
    }
    select.value = item[key];
    select.addEventListener("change", () => { item[key] = select.value; });
    return field(title, select);
}

function reorder(from, to) {
    if (from === to || to < 0 || to >= draft.items.length) {
        return;
    }
    const [item] = draft.items.splice(from, 1);
    draft.items.splice(to, 0, item);
    renderEditorItems();
    $("editor-items").children[to]?.querySelector("[data-reorder]")?.focus();
}

function renderEditorItems() {
    const used = new Set(draft.items.map((item) => item.media_id));
    const mediaById = new Map(library.map((media) => [media.id, media]));
    mediaOptions($("entry-choice"), library.filter((item) => !used.has(item.id)));
    const entries = draft.items.map((item, index) => {
        const media = mediaById.get(item.media_id);
        const name = media?.name ?? `Média ${item.media_id}`;
        const row = el("li", "", "editor-entry");
        const header = el("div", "", "entry-head");
        const handle = el("span", "Glisser", "drag-handle");
        handle.draggable = true;
        handle.addEventListener("dragstart", (event) => {
            event.dataTransfer.setData("text/plain", String(index));
            dragIndex = index;
            row.setAttribute("data-dragging", "");
        });
        handle.addEventListener("dragend", () => {
            dragIndex = null;
            row.removeAttribute("data-dragging");
        });
        row.addEventListener("dragover", (event) => {
            if (dragIndex !== null) event.preventDefault();
        });
        row.addEventListener("drop", (event) => {
            if (dragIndex !== null) {
                event.preventDefault();
                reorder(dragIndex, index);
                dragIndex = null;
            }
        });
        header.append(el("h3", name), handle);
        const inputs = el("div", "", "form-grid");
        const enabled = el("input");
        enabled.type = "checkbox";
        enabled.checked = item.enabled;
        enabled.addEventListener("change", () => { item.enabled = enabled.checked; });
        const enabledLabel = field("Diffuser ce média", enabled);
        enabledLabel.className = "check";
        const length = el("input");
        length.type = "number";
        length.min = "0.001";
        length.max = "86400";
        length.step = "any";
        length.value = item.duration_seconds ?? "";
        length.placeholder = "Par défaut";
        length.addEventListener("input", () => { item.duration_seconds = length.value === "" ? null : Number(length.value); });
        inputs.append(enabledLabel, field("Durée (s)", length));
        inputs.append(entrySelect(item, "fit", "Ajustement", mediaFits));
        if (media?.kind === "image") {
            inputs.append(entrySelect(item, "display_format", "Format d’affichage", imageFormats));
        }
        for (const [key, title] of [["starts_at", "Début"], ["ends_at", "Fin"]]) {
            const date = el("input");
            date.type = "datetime-local";
            date.step = "1";
            date.value = localTime(item[key]);
            date.addEventListener("input", () => {
                item[key] = date.value ? new Date(date.value).toISOString() : null;
            });
            inputs.append(field(title, date));
        }
        const actions = el("div", "", "actions");
        const up = button("Monter", () => reorder(index, index - 1));
        const down = button("Descendre", () => reorder(index, index + 1));
        up.disabled = index === 0;
        down.disabled = index === draft.items.length - 1;
        up.setAttribute("aria-label", `Monter ${name}`);
        down.setAttribute("aria-label", `Descendre ${name}`);
        if (!up.disabled) up.dataset.reorder = "";
        if (!down.disabled) down.dataset.reorder = "";
        actions.append(up, down, button("Retirer", () => {
            draft.items.splice(index, 1);
            renderEditorItems();
        }, "danger"));
        row.append(header, inputs, actions);
        return row;
    });
    $("editor-items").replaceChildren(...entries);
}

$("add-entry").addEventListener("click", () => {
    const id = Number($("entry-choice").value);
    if (id && draft && !draft.items.some((item) => item.media_id === id)) {
        draft.items.push({
            media_id: id, enabled: true, duration_seconds: null, starts_at: null, ends_at: null,
            fit: "contain", display_format: "a4-portrait",
        });
        renderEditorItems();
    }
});

bindForm("playlist-editor", async () => {
    const {id, items, editRevision} = draft;
    const fields = $("playlist-editor").elements;
    await api(id ? `/playlists/${id}` : "/playlists", {
        method: id ? "PUT" : "POST", data: {
            name: fields.name.value.trim(), mode: fields.mode.value,
            ...(id || fields.transition.value ? {transition: fields.transition.value} : {}),
            background: fields.background.value, audio: fields.audio.checked, items,
            ...(id ? {edit_revision: editRevision} : {}),
        },
    });
    closeEditor();
    await loadPlaylists();
    feedback("Playlist enregistrée.");
});

async function priority(mediaId, seconds = null) {
    const state = await api("/player/priority", {method: "POST", data: {media_id: mediaId, duration_seconds: seconds}});
    renderPlayer(state);
    feedback("Diffusion immédiate envoyée.");
}

for (const node of selectAll("[data-command]")) {
    node.addEventListener("click", () => perform(node, async () => {
        renderPlayer(await api(`/player/commands/${node.dataset.command}`, {method: "POST"}));
        feedback("Commande envoyée.");
    }));
}

bindForm("priority-form", () => priority(Number($("priority-media").value), Number($("priority-duration").value) || null));
$("volume").addEventListener("input", () => {
    volumeDirty = true;
    text("volume-value", `${$("volume").value} %`);
});
bindForm("volume-form", async () => {
    const state = await api("/player/output", {method: "PUT", data: {volume: Number($("volume").value)}});
    volumeDirty = false;
    renderPlayer(state);
    feedback("Volume réglé.");
});
for (const node of selectAll("[data-blackout]")) {
    node.addEventListener("click", () => perform(node, async () => {
        const state = await api("/player/output", {method: "PUT", data: {blackout_seconds: Number(node.dataset.blackout)}});
        renderPlayer(state);
        feedback(state.blackout ? "Écran noir pour une minute." : "Image rétablie.");
    }));
}

async function loadSettings() {
    const [display, system, hotspot, clock] = await Promise.all([
        api("/settings/display"), api("/system/status"), api("/settings/hotspot"), api("/settings/clock"),
    ]);
    const fields = $("display-form").elements;
    for (const key of ["orientation", "duration_seconds", "transition"]) {
        fields[key].value = display[key];
    }
    $("hostname").value = system.hostname;
    $("hostname-form").querySelector("button").disabled = !system.manageable;
    renderHotspot(hotspot, true);
    renderClock(clock);
    scheduleHotspot();
}

function renderClock(clock) {
    text("clock-info", clock.trusted ? "Horloge reconnue pour la programmation."
        : "Horloge non confirmée. Seuls les médias sans horaire sont diffusés.");
    $("system-clock").value = localTime(clock.datetime);
}

async function checkForUpdate() {
    try {
        const release = await api("/system/update/available");
        if (release.update_available) {
            const label = `PiCarousel ${release.latest_version} est disponible. Mettez à jour le Raspberry Pi.`;
            text("update-notice-label", label);
            text("update-announcement", label);
            text("update-recommendation", `${label} Version installée : ${release.installed_version}.`);
            $("update-notice").title = label;
            $("update-notice").hidden = false;
            $("update-recommendation").hidden = false;
        }
    } catch { /* La vérification est facultative hors ligne. */ }
}

$("update-notice").addEventListener("click", () => {
    openTab("settings").catch(onError);
    $("update-heading").focus();
});

function renderUpdate(status) {
    const messages = {
        unavailable: "Disponible sur le Raspberry Pi après installation du service de mise à jour.",
        unconfigured: "Configurez la clé publique des paquets sur le Raspberry Pi.",
        idle: "Prêt à rechercher une mise à jour ou à recevoir un paquet signé.",
        checking: "Recherche d’une version stable sur GitHub…",
        downloading: "Téléchargement du paquet signé…",
        verifying: "Vérification du paquet reçu…",
        installing: "Sauvegarde et installation de la nouvelle version…",
        rebooting: "Le Raspberry Pi redémarre. Reconnectez-vous à son Wi-Fi si nécessaire.",
        updated: "Mise à jour installée et Raspberry Pi redémarré.",
        current: "PiCarousel est déjà à jour.",
    };
    const failures = {
        network: "GitHub est inaccessible. Vérifiez le Wi-Fi Internet, son mot de passe et l’heure du Raspberry Pi.",
        release: "Le paquet signé correspondant à ce Raspberry Pi est indisponible sur GitHub.",
        download: "Téléchargement interrompu. Relancez la recherche.",
        hotspot: "Le Pi n’a pas pu rétablir son hotspot. La récupération automatique va réessayer.",
        verify: "Paquet refusé. Vérifiez le fichier et sa signature.",
        install: "Échec de l’installation. Consultez le journal de mise à jour sur le Pi.",
        reboot: "Version installée. Relancez la mise à jour pour réessayer le redémarrage.",
        interrupted: "Mise à jour interrompue. Consultez le journal de mise à jour sur le Pi.",
        space: "Espace disque insuffisant pour préparer la mise à jour. Libérez de l’espace sur le Raspberry Pi.",
    };
    updatePending = ["checking", "downloading", "verifying", "installing", "rebooting"].includes(status.phase);
    const message = messages[status.phase] ?? failures[status.error] ?? "Échec de la mise à jour.";
    text("update-info", message);
    setUpdateButtons(updateSending || updatePending || ["unavailable", "unconfigured"].includes(status.phase));
}

function setUpdateButtons(disabled) {
    $("update-start").disabled = disabled;
    $("update-online-start").disabled = disabled;
}

function scheduleUpdate() {
    clearTimeout(updateTimer);
    if (updatePending && tab === "settings" && !document.hidden) {
        updateTimer = setTimeout(refreshUpdate, 5000);
    }
}

async function refreshUpdate() {
    if (updateRefreshing || updateSending || tab !== "settings" || document.hidden) return;
    updateRefreshing = true;
    try {
        const status = await api("/system/update");
        updateLastContact = Date.now();
        if (!updateSending) renderUpdate(status);
    } catch {
        if (updateSending) return;
        updatePending = updatePending && Date.now() - updateLastContact < 900000;
        text("update-info", updatePending
            ? "Connexion interrompue. Le suivi reprendra dès que le Raspberry Pi sera joignable."
            : "État de la mise à jour indisponible. Rouvrez les paramètres après reconnexion.");
        setUpdateButtons(true);
    } finally {
        updateRefreshing = false;
        scheduleUpdate();
    }
}

async function submitUpdate(path, options, message) {
    updateSending = true;
    setUpdateButtons(true);
    feedback();
    text("update-info", message);
    try {
        renderUpdate(await api(path, {method: "POST", ...options}));
        return true;
    } catch (error) {
        onError(error);
        updatePending = true;
        return false;
    } finally {
        updateSending = false;
        updateLastContact = Date.now();
        scheduleUpdate();
    }
}

$("update-online-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    if (updateSending || updatePending) return;
    const ssid = $("update-wifi-ssid").value.trim();
    const password = $("update-wifi-password").value;
    if (Boolean(ssid) !== Boolean(password)) {
        feedback("Renseignez le nom et le mot de passe du Wi-Fi Internet, ou laissez les deux champs vides.", true);
        return;
    }
    if (!window.confirm("Rechercher et installer la mise à jour ? Le Wi-Fi de PiCarousel peut se couper temporairement et le Pi redémarrera après l’installation.")) return;
    if (await submitUpdate("/system/update/online", {data: ssid ? {ssid, password} : null}, "Lancement de la recherche…")) {
        $("update-wifi-password").value = "";
        $("update-wifi-ssid").value = "";
    }
});

$("update-form").addEventListener("submit", async (event) => {
    event.preventDefault();
    const file = $("update-file").files[0];
    if (updateSending || updatePending || !file) return;
    if (file.size > 1024 ** 3) {
        feedback("Le paquet ne peut pas dépasser 1 Gio.", true);
        return;
    }
    if (!window.confirm("Envoyer le paquet et redémarrer le Raspberry Pi après l’installation ? La diffusion sera interrompue.")) return;
    await submitUpdate("/system/update", {file}, "Envoi du paquet au Raspberry Pi…");
});

document.addEventListener("visibilitychange", () => {
    clearTimeout(updateTimer);
    refreshUpdate();
});

bindForm("clock-form", async () => {
    const value = new Date($("system-clock").value);
    const clock = await api("/settings/clock", {method: "PUT", data: {datetime: value.toISOString()}});
    renderClock(clock);
    feedback("Horloge réglée. La synchronisation NTP est désactivée.");
});

bindForm("display-form", async () => {
    const {orientation, duration_seconds, transition} = Object.fromEntries(new FormData($("display-form")));
    await api("/settings/display", {method: "PUT", data: {orientation, duration_seconds: Number(duration_seconds), transition}});
    feedback("Réglages d’affichage enregistrés.");
});
bindForm("hostname-form", async () => {
    const result = await api("/settings/hostname", {method: "PUT", data: {hostname: $("hostname").value.trim()}});
    $("hostname").value = result.hostname;
    feedback("Nom système modifié.");
});
function hideHotspotQR() {
    if (hotspotQR) {
        URL.revokeObjectURL(hotspotQR);
        hotspotQR = null;
    }
    $("hotspot-qr-image").removeAttribute("src");
    $("hotspot-qr-panel").hidden = true;
}

function renderHotspot(status, fill = false) {
    if (status.trial_id !== hotspotStatus?.trial_id || status.ssid !== hotspotStatus?.ssid) {
        hideHotspotQR();
    }
    hotspotStatus = status;
    if (fill) $("ssid").value = status.pending_ssid ?? status.ssid ?? "";
    $("hotspot-save").disabled = !status.manageable || Boolean(status.trial_id);
    $("hotspot-confirm").hidden = status.phase !== "trial" || !status.active;
    $("wifi-qr").disabled = !status.ssid;
    const state = status.active ? "Actif" : status.ssid ? "Inactif" : "Non installé";
    const line = [state, status.ssid, status.interface, `http://${status.address}/`].filter(Boolean).join(" · ");
    let detail = "";
    if (status.phase === "queued") {
        detail = ` Reconnectez-vous à « ${status.pending_ssid} » après l’interruption Wi-Fi, puis confirmez.`;
    } else if (status.phase === "trial") {
        const remaining = Math.max(0, Math.ceil(status.deadline - Date.now() / 1000));
        detail = ` Confirmez le réseau dans les ${remaining} prochaines secondes.`;
    } else if (status.phase === "rolled_back") {
        detail = " La configuration précédente a été restaurée.";
    }
    text("hotspot-info", line + detail);
}

function scheduleHotspot() {
    clearTimeout(hotspotTimer);
    if (tab === "settings" && !document.hidden) {
        hotspotTimer = setTimeout(refreshHotspot, hotspotStatus?.trial_id ? 2000 : 8000);
    }
}

async function refreshHotspot() {
    if (tab !== "settings" || document.hidden || hotspotRefreshing) {
        return;
    }
    hotspotRefreshing = true;
    try {
        const status = await api("/settings/hotspot");
        if (tab === "settings") renderHotspot(status);
    } catch (error) {
        if (tab === "settings") {
            text("hotspot-info", hotspotStatus?.trial_id
                ? "Connexion interrompue pendant l’essai. Reconnectez-vous au nouveau réseau pour confirmer."
                : error.message);
        }
    } finally {
        hotspotRefreshing = false;
        scheduleHotspot();
    }
}

document.addEventListener("visibilitychange", scheduleHotspot);

bindForm("hotspot-form", async () => {
    const status = await api("/settings/hotspot", {method: "PUT", data: {
        ssid: $("ssid").value.trim(), password: $("wifi-password").value || null,
    }});
    $("wifi-password").value = "";
    renderHotspot(status, true);
    scheduleHotspot();
    feedback(status.trial_id
        ? "Le point d’accès va redémarrer. Reconnectez-vous au nouveau réseau et confirmez-le depuis les paramètres."
        : "Le réseau utilise déjà ces réglages.");
});

$("hotspot-confirm").addEventListener("click", (event) => perform(event.currentTarget, async () => {
    const status = await api("/settings/hotspot/confirm", {
        method: "POST", data: {trial_id: hotspotStatus.trial_id},
    });
    renderHotspot(status, true);
    scheduleHotspot();
    feedback("Réseau confirmé.");
}));

for (const kind of ["wifi", "admin"]) {
    $(kind + "-qr").addEventListener("click", (event) => perform(event.currentTarget, async () => {
        const image = await api(`/settings/hotspot/qr/${kind}`, {blob: true});
        if (tab !== "settings") return;
        hideHotspotQR();
        hotspotQR = URL.createObjectURL(image);
        const title = kind === "wifi" ? "Connexion au Wi-Fi PiCarousel" : "Accès à l’administration PiCarousel";
        $("hotspot-qr-image").src = hotspotQR;
        $("hotspot-qr-image").alt = title;
        text("hotspot-qr-caption", title);
        $("hotspot-qr-panel").hidden = false;
    }));
}

$("hide-hotspot-qr").addEventListener("click", hideHotspotQR);

document.addEventListener("DOMContentLoaded", () => {
    openTab("dashboard").catch(onError);
    checkForUpdate();
});
