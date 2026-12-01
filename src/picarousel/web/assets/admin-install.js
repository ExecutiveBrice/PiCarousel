"use strict";

if (window.isSecureContext && "serviceWorker" in navigator) {
    const installButton = document.getElementById("install-app");
    let installPrompt;

    window.addEventListener("beforeinstallprompt", (event) => {
        event.preventDefault();
        installPrompt = event;
        installButton.hidden = false;
    });

    installButton.addEventListener("click", async () => {
        const prompt = installPrompt;
        installPrompt = undefined;
        installButton.hidden = true;
        await prompt?.prompt();
    });

    window.addEventListener("appinstalled", () => {
        installPrompt = undefined;
        installButton.hidden = true;
    });

    navigator.serviceWorker.register("/admin-worker.js").catch((error) => {
        console.warn("Le mode hors connexion de PiCarousel est indisponible.", error);
    });
}
