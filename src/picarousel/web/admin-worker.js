"use strict";

const cachePrefix = "picarousel-admin-";
const cacheName = cachePrefix + "v1";
const offlinePage = "/admin-offline";
const stylesheet = "/assets/admin.css";

self.addEventListener("install", (event) => {
    event.waitUntil(caches.open(cacheName).then((cache) => cache.addAll([
        new Request(offlinePage, {cache: "reload"}),
        new Request(stylesheet, {cache: "reload"}),
    ])));
});

self.addEventListener("activate", (event) => {
    event.waitUntil((async () => {
        const names = await caches.keys();
        await Promise.all(names.filter((name) => name.startsWith(cachePrefix) && name !== cacheName)
            .map((name) => caches.delete(name)));
        await self.clients.claim();
    })());
});

async function networkWithFallback(request, fallback) {
    try {
        const response = await fetch(request);
        if (response.status < 500) return response;
    } catch {
        // La connexion au Raspberry Pi peut être perdue entre deux requêtes.
    }
    const cache = await caches.open(cacheName);
    return await cache.match(fallback) ?? Response.error();
}

self.addEventListener("fetch", (event) => {
    const {request} = event;
    const url = new URL(request.url);
    if (request.method !== "GET" || url.origin !== self.location.origin) return;

    if (request.mode === "navigate" && url.pathname === "/") {
        event.respondWith(networkWithFallback(request, offlinePage));
    } else if (request.destination === "style" && url.pathname === stylesheet) {
        event.respondWith(networkWithFallback(request, stylesheet));
    }
});
