"""Recette Chromium réelle avec interceptions HTTP et réseau externe interdit."""

import os
import re
from io import BytesIO
from urllib.parse import urlsplit

from playwright.sync_api import expect, sync_playwright

from picarousel import __version__, releases


def test_chromium_renders_the_local_pages_without_external_requests(client, monkeypatch):
    monkeypatch.setattr(releases, "urlopen", lambda *args, **kwargs: BytesIO(b'{"tag_name":"v9999.0.0"}'))
    with sync_playwright() as playwright:
        browser = playwright.chromium.launch(
            executable_path=os.environ.get("PICAROUSEL_BROWSER_BINARY"),
            args=["--disable-background-networking"],
        )
        with browser.new_context(viewport={"width": 390, "height": 844}, service_workers="block") as context:
            external = []
            seen = set()
            errors = []

            def route_request(route):
                url = urlsplit(route.request.url)
                if (url.scheme, url.netloc) != ("http", "testserver"):
                    external.append(route.request.url)
                    route.abort()
                    return
                target = url.path + (f"?{url.query}" if url.query else "")
                seen.add(url.path)
                result = client.request(route.request.method, target, headers=route.request.headers,
                                        content=route.request.post_data_buffer)
                route.fulfill(status=result.status_code, headers=dict(result.headers), body=result.content)

            context.route("**/*", route_request)
            page = context.new_page()
            page.on("pageerror", lambda error: errors.append(str(error)))
            page.on("console", lambda message: errors.append(message.text)
                    if "Content Security Policy" in message.text else None)
            for path, marker in [
                ("/", "Tableau de bord"),
                ("/docs", "API locale PiCarousel"),
                ("/player", "Aucun média à diffuser."),
                ("/swagger", None),
            ]:
                response = page.goto("http://testserver" + path)
                assert response.status == 200
                if marker is None:
                    locator = page.get_by_role(
                        "heading", name=re.compile(rf"^PiCarousel {re.escape(__version__)}(?:\s|$)"), level=1
                    )
                else:
                    locator = page.get_by_text(marker, exact=True).first
                expect(locator).to_be_visible(timeout=10000)
                if path == "/":
                    expect(page.get_by_text("En attente", exact=True).first).to_be_visible()
                    page.get_by_role("button", name=re.compile(r"PiCarousel 9999\.0\.0 est disponible")).click()
                    expect(page.get_by_role("heading", name="Mise à jour de PiCarousel")).to_be_focused()
                    expect(page.locator("#update-recommendation")).to_contain_text("9999.0.0")
                    expect(page.get_by_role("heading", name="Date et heure du Pi")).to_be_visible()
                    expect(page.locator("#clock-info")).not_to_be_empty()
                assert page.evaluate("""async () => {
                    const icon = document.querySelector('link[rel="icon"]');
                    return (await fetch(icon.href)).ok;
                }""")
            expect(page.locator(".swagger-ui .opblock").first).to_be_visible()
            page.get_by_role("button", name="GET /api/v1/health Health", exact=True).click()
            page.get_by_role("button", name="Try it out", exact=True).click()
            page.get_by_role("button", name="Execute", exact=True).click()
            expect(page.locator(".live-responses-table")).to_contain_text('"ok"')
            assert {"/openapi.json", "/assets/swagger/swagger-ui-bundle.js",
                    "/assets/swagger/swagger-ui.css", "/assets/swagger/favicon-32x32.png",
                    "/assets/icon.svg", "/assets/admin.js", "/assets/player.js"} <= seen
            assert not external
            assert not errors
