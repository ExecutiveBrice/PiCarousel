import sqlite3
from contextlib import closing
from html.parser import HTMLParser
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from picarousel.app import create_app
from picarousel.config import Settings
from picarousel.catalog import Catalog


def test_starts_with_empty_catalog(client: TestClient, data_dir: Path):
    health = client.get("/api/v1/health")
    assert health.status_code == 200
    assert health.json() == {"status": "ok"}
    assert health.headers["cache-control"] == "no-store"
    assert (data_dir / "catalog.sqlite3").is_file()
    assert (data_dir / "media").is_dir()
    playlist = client.get("/api/v1/playlist")
    assert playlist.json() == {"items": []}
    assert playlist.headers["cache-control"] == "no-store"


def test_health_detects_missing_database(client: TestClient, data_dir: Path):
    database = data_dir / "catalog.sqlite3"
    database.rename(data_dir / "catalog-backup.sqlite3")
    response = client.get("/api/v1/health")
    assert response.status_code == 503
    assert response.json() == {"detail": "Catalogue indisponible."}
    assert not database.exists()


def test_data_directory_can_be_set_by_environment(monkeypatch, data_dir: Path):
    monkeypatch.setenv("PICAROUSEL_DATA_DIR", str(data_dir))
    with TestClient(create_app()) as client:
        assert client.get("/api/v1/health").status_code == 200
    assert (data_dir / "catalog.sqlite3").is_file()


def test_catalog_reopens_after_shutdown(data_dir: Path):
    settings = Settings(data_dir=data_dir)
    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/health").status_code == 200
    with Catalog(data_dir).write() as connection:
        connection.execute("INSERT INTO playlists (name, mode, transition) VALUES ('Test', 'sequential', 'cut')")
        connection.execute("UPDATE player SET playlist_id = 2")
    with TestClient(create_app(settings)) as client:
        assert client.app.state.playback.state().playlist_id == 2


def test_concurrent_server_cannot_recover_live_staging(client, data_dir: Path):
    unfinished = data_dir / ".staging" / "import-live"
    unfinished.mkdir()
    with pytest.raises(RuntimeError, match="déjà utilisé"), TestClient(create_app(Settings(data_dir=data_dir))):
        pytest.fail("Le répertoire est déjà utilisé par le premier serveur")
    assert unfinished.is_dir()


def test_start_rejects_unknown_database_version(data_dir: Path):
    data_dir.mkdir()
    with closing(sqlite3.connect(data_dir / "catalog.sqlite3")) as connection:
        connection.execute("PRAGMA user_version = 999")
    with pytest.raises(RuntimeError, match="999"), TestClient(create_app(Settings(data_dir=data_dir))):
        pytest.fail("Le démarrage aurait dû échouer")


@pytest.mark.parametrize("route, marker", [
    ("/", "Administration PiCarousel"),
    ("/player", "Lecteur PiCarousel"),
    ("/docs", "API locale PiCarousel"),
])
def test_local_pages(client: TestClient, route: str, marker: str):
    response = client.get(route)
    assert response.status_code == 200
    assert response.headers["content-type"].startswith("text/html")
    assert marker in response.text
    style = "admin.css" if route == "/" else "site.css"
    assert f'href="/assets/{style}"' in response.text
    assert 'src="http' not in response.text
    assert 'href="http' not in response.text


@pytest.mark.parametrize("filename", ["site.css", "admin.js", "player.js"])
def test_static_assets_are_served_locally(client: TestClient, filename: str):
    assert client.get(f"/assets/{filename}").status_code == 200


def test_admin_pwa_is_served_locally(client: TestClient):
    manifest = client.get("/assets/admin.webmanifest")
    assert manifest.headers["content-type"] == "application/manifest+json"
    config = manifest.json()
    assert config["start_url"] == config["scope"] == "/"
    assert config["display"] == "standalone"
    for icon in config["icons"]:
        response = client.get(icon["src"])
        assert response.headers["content-type"] == "image/png"
        with Image.open(BytesIO(response.content)) as image:
            assert image.size == tuple(map(int, icon["sizes"].split("x")))
    worker = client.get("/admin-worker.js")
    assert worker.headers["content-type"].startswith("text/javascript")
    assert worker.headers["cache-control"] == "no-cache"
    assert client.get("/admin-offline").status_code == 200


@pytest.mark.parametrize("route", ["/", "/player", "/docs", "/swagger"])
def test_page_references_only_packaged_assets(client, route):
    class Assets(HTMLParser):
        def handle_starttag(self, tag, attrs):
            field = {"script": "src", "link": "href"}.get(tag)
            if field:
                path = dict(attrs)[field]
                assert path.startswith("/assets/")
                assert client.get(path).status_code == 200

    response = client.get(route)
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    Assets().feed(response.text)
    if route == "/swagger":
        initializer = client.get("/assets/swagger-init.js").text
        assert 'url: "/openapi.json"' in initializer
        assert "validatorUrl: null" in initializer


def test_openapi_documents_rest_contract(client: TestClient):
    response = client.get("/openapi.json")
    assert response.status_code == 200
    assert response.json()["info"]["version"] == "1.0.0"
    paths = response.json()["paths"]
    assert set(paths) == {f"/api/v1{path}" for path in (
        "/health", "/playlist", "/media", "/media/disk", "/media/unused", "/media/{media_id}",
        "/media/{media_id}/thumbnail", "/playlists", "/playlists/{playlist_id}",
        "/playlists/{playlist_id}/activate", "/player/state", "/player/commands/{command}",
        "/player/priority", "/player/output", "/kiosk/state", "/kiosk/advance", "/kiosk/report",
        "/system/status", "/system/update", "/settings/display", "/settings/hostname", "/settings/hotspot",
        "/settings/hotspot/confirm", "/settings/hotspot/qr/{kind}", "/settings/clock", "/settings/diagnostic",
    )}
    media_responses = paths["/api/v1/media/{media_id}"]["get"]["responses"]
    assert {"200", "206", "404", "416", "422"} <= media_responses.keys()
    assert "video/mp4" in media_responses["200"]["content"]
    assert response.json()["components"]["schemas"]["MediaDetails"]["properties"]["wifi_qr"]["type"] == "boolean"
    upload = paths["/api/v1/media"]["post"]
    assert {"201", "400", "403", "409", "413", "415", "503", "507"} <= upload["responses"].keys()
    assert upload["requestBody"]["content"]["multipart/form-data"]["schema"]["required"] == ["files"]
    assert "security" not in upload
    assert "securitySchemes" not in response.json()["components"]
    assert "security" not in paths["/api/v1/playlist"]["get"]
    assert "202" in paths["/api/v1/system/update"]["post"]["responses"]
    assert "application/octet-stream" in paths["/api/v1/system/update"]["post"]["requestBody"]["content"]


def test_v2_migration_preserves_player_foreign_keys_and_playlist_sequence(data_dir):
    from picarousel.catalog import SCHEMA

    data_dir.mkdir()
    with closing(sqlite3.connect(data_dir / "catalog.sqlite3")) as connection, connection:
        for statement in SCHEMA:
            if "CREATE TABLE playlists (" in statement:
                statement = """CREATE TABLE playlists (
                    id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL COLLATE NOCASE UNIQUE,
                    mode TEXT NOT NULL, transition TEXT NOT NULL CHECK (transition IN ('cut', 'fade'))
                )"""
            statement = statement.replace("        command_revision INTEGER NOT NULL DEFAULT 0,\n", "")
            connection.execute(statement)
        connection.execute("INSERT INTO playlists (id, name, mode, transition) VALUES (9, 'Écran', 'shuffle', 'fade')")
        connection.execute("INSERT INTO media (id, name, format) VALUES (7, 'Affiche', 'png')")
        connection.execute("INSERT INTO playlist_items (playlist_id, media_id, position, enabled) VALUES (9, 7, 0, 1)")
        connection.execute("UPDATE player SET playlist_id = 9, cursor = 7, status = 'paused', revision = 4")
        connection.execute("UPDATE sqlite_sequence SET seq = 20 WHERE name = 'playlists'")
        connection.execute("PRAGMA user_version = 2")
    with TestClient(create_app(Settings(data_dir=data_dir))) as client:
        current = client.app.state.playback.state()
        assert (current.playback_id, current.status, current.transition) == ("4:7", "paused", "fade")
        assert (current.fit, current.background, current.audio) == ("contain", "#000000", False)
        with client.app.state.catalog.write() as connection:
            assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
            result = connection.execute(
                "INSERT INTO playlists (name, mode, transition) VALUES ('Nouveau', 'sequential', 'slide')"
            )
            assert result.lastrowid == 21
