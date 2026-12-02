"use strict";

// Les navigateurs qui ont installé l'ancien worker vérifient encore cette URL.
self.addEventListener("install", (event) => {
    event.waitUntil(self.skipWaiting());
});

self.addEventListener("activate", (event) => {
    event.waitUntil((async () => {
        try {
            const names = await caches.keys();
            await Promise.all(names.filter((name) => name.startsWith("picarousel-admin-"))
                .map((name) => caches.delete(name)));
        } finally {
            await self.registration.unregister();
        }
    })());
});
