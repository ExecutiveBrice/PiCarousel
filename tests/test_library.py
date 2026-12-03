import errno
import hashlib
import io
import os
import sqlite3
import subprocess
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from conftest import image_bytes
from picarousel.administration import LocalSystem, wifi_payload
from picarousel.app import create_app
from picarousel.catalog import Catalog
from picarousel.config import Settings
from picarousel.errors import DomainError
from picarousel.media import MediaLibrary, Upload


def upload(client, filename, content, claimed_type="application/octet-stream"):
    return client.post("/api/v1/media", files=[("files", (filename, content, claimed_type))])


def test_wifi_qr_uses_the_library_and_keeps_playlist_settings_when_replaced(data_dir, monkeypatch):
    credentials = {"ssid": "PiCarousel", "password": "ancienne-cle-wifi"}
    old_image = image_bytes(color="red")
    new_image = image_bytes(color="blue")
    payloads = []

    def exchange(operation, **fields):
        if operation == "confirm":
            credentials["password"] = "nouvelle-cle-wifi"
        return credentials.copy()

    def encode(payload):
        payloads.append(payload)
        return old_image if "ancienne" in payload else new_image

    monkeypatch.setattr(LocalSystem, "hotspot_exchange", staticmethod(exchange))
    monkeypatch.setattr(LocalSystem, "encode_qr", staticmethod(encode))
    settings = Settings(data_dir=data_dir)
    with TestClient(create_app(settings)) as client:
        qr, = client.get("/api/v1/media").json()
        assert qr["wifi_qr"] and qr["kind"] == "image"
        initial_card = client.get(qr["url"])
        with Image.open(io.BytesIO(initial_card.content)) as image:
            assert image.height > 64 and image.getpixel((image.width // 2, 30)) == (255, 0, 0)
            assert image.crop((0, 84, image.width, image.height)).convert("L").getextrema() == (0, 255)
        assert initial_card.status_code == 200
        assert initial_card.headers["cache-control"] == "no-store"
        thumbnail = client.get(qr["thumbnail_url"])
        assert thumbnail.status_code == 200
        assert thumbnail.headers["cache-control"] == "no-store"
        assert client.get("/api/v1/playlist").json() == {"items": []}
        assert client.app.state.playback.state().media.id == qr["id"]

        photo, = upload(client, "Affiche.png", image_bytes(color="green")).json()
        playlist = {"name": "Par défaut", "items": [
            {"media_id": photo["id"]}, {"media_id": qr["id"], "duration_seconds": 15, "enabled": False},
        ]}
        assert client.put("/api/v1/playlists/1", json=playlist).status_code == 200
        confirmed = client.post("/api/v1/settings/hotspot/confirm", json={"trial_id": "0" * 16})
        assert confirmed.status_code == 200
        current_photo, current_qr = client.get("/api/v1/media").json()
        assert current_photo == photo and current_qr["id"] != qr["id"]
        updated_card = client.get(current_qr["url"])
        with Image.open(io.BytesIO(updated_card.content)) as image:
            assert image.getpixel((image.width // 2, 30)) == (0, 0, 255)
        assert client.get(qr["url"]).status_code == 404
        items = client.get("/api/v1/playlists/1").json()["items"]
        assert [item["media_id"] for item in items] == [photo["id"], current_qr["id"]]
        assert (items[1]["duration_seconds"], items[1]["enabled"]) == (15, False)

        playlist["items"].pop()
        assert client.put("/api/v1/playlists/1", json=playlist).status_code == 200
        assert client.delete(current_qr["url"]).json() == {"ids": [current_qr["id"]]}

    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/media").json() == [photo]
    credentials["password"] = "cle-reinitialisee"
    with TestClient(create_app(settings)) as client:
        items = client.get("/api/v1/playlists/1").json()["items"]
        _, regenerated = client.get("/api/v1/media").json()
        assert regenerated["wifi_qr"] and items[1]["media_id"] == regenerated["id"]
    assert len(payloads) == 3


@pytest.mark.parametrize("delete_image", [False, True])
def test_wifi_qr_layout_upgrade_respects_removal_from_the_playlist(data_dir, monkeypatch, delete_image):
    credentials = {"ssid": "PiCarousel", "password": "cle-wifi-existante"}
    monkeypatch.setattr(LocalSystem, "hotspot_exchange", staticmethod(lambda _: credentials))
    monkeypatch.setattr(LocalSystem, "encode_qr", staticmethod(lambda _: image_bytes()))
    settings = Settings(data_dir=data_dir)
    with TestClient(create_app(settings)) as client:
        qr, = client.get("/api/v1/media").json()
        assert client.put("/api/v1/playlists/1", json={"name": "Par défaut", "items": []}).status_code == 200
        if delete_image:
            assert client.delete(qr["url"]).json() == {"ids": [qr["id"]]}
        with client.app.state.catalog.write() as connection:
            credentials_digest = hashlib.sha256(wifi_payload(**credentials).encode()).hexdigest()
            legacy_digest = f"{credentials_digest}:192.168.4.1:picarousel.home.arpa"
            connection.execute("UPDATE wifi_enrollment SET digest = ?", (legacy_digest,))

    with TestClient(create_app(settings)) as client:
        assert client.get("/api/v1/playlists/1").json()["items"] == []
        media = client.get("/api/v1/media").json()
        if delete_image:
            assert media == []
        else:
            updated, = media
            assert updated["wifi_qr"] and updated["id"] != qr["id"]
            with Image.open(io.BytesIO(client.get(updated["url"]).content)) as image:
                assert image.height == 24 * 2 + 100


@pytest.mark.parametrize(("format", "extension"), [("JPEG", "jpg"), ("PNG", "png"), ("WEBP", "webp"), ("GIF", "gif")])
def test_import_detects_image_contents_and_creates_thumbnail(client, format, extension):
    content = image_bytes(format)
    response = upload(client, "image.mp4", content, "video/mp4")
    assert response.status_code == 201, response.text
    item, = response.json()
    assert item["format"] == extension and item["kind"] == "image"
    assert item["sha256"] == hashlib.sha256(content).hexdigest()
    assert item["size_bytes"] == len(content)
    assert item["codec"] is None
    served = client.get(item["url"])
    assert served.content == content
    assert served.headers["content-type"] == item["mime_type"]
    thumbnail = client.get(item["thumbnail_url"])
    assert thumbnail.status_code == 200
    with Image.open(io.BytesIO(thumbnail.content)) as image:
        assert image.format == "JPEG" and image.size == (32, 24)
        image.load()


def test_import_real_h264_and_serve_ranges(client, mp4_bytes):
    response = upload(client, "video.jpeg", mp4_bytes, "image/jpeg")
    assert response.status_code == 201, response.text
    item, = response.json()
    assert (item["format"], item["kind"], item["codec"]) == ("mp4", "video", "h264")
    selected = client.get(item["url"], headers={"Range": "bytes=4-11"})
    assert selected.status_code == 206 and selected.content == mp4_bytes[4:12]
    with Image.open(io.BytesIO(client.get(item["thumbnail_url"]).content)) as image:
        assert image.format == "JPEG" and max(image.size) <= 320
        image.load()


def test_import_rejects_audio_only_mp4(client, tmp_path):
    path = tmp_path / "audio.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "sine=frequency=440",
        "-t", "0.1", "-c:a", "aac", str(path),
    ], check=True, timeout=15)
    assert upload(client, path.name, path.read_bytes()).status_code == 415


@pytest.mark.parametrize("data", [b"", b"<svg></svg>", b"\x00\x00\x00\x10ftypmp42\x00\x00\x00\x00", b"RIFFfakeWEBP"])
def test_import_rejects_invalid_contents(client, data, data_dir):
    assert upload(client, "faux.png", data, "image/png").status_code == 415
    assert client.get("/api/v1/media").json() == []
    assert list((data_dir / ".staging").iterdir()) == []


def test_import_rejects_truncated_image(client):
    assert upload(client, "broken.jpg", image_bytes("JPEG")[:100]).status_code == 415


def test_import_requires_multipart_file_fields(client):
    assert client.post("/api/v1/media", json={}).status_code == 415
    assert client.post("/api/v1/media", files={"photo": ("image.png", image_bytes())}).status_code == 400
    batch = [("files", (f"{i}.png", image_bytes())) for i in range(9)]
    assert client.post("/api/v1/media", files=batch).status_code == 400


def test_incomplete_multipart_cannot_publish_the_completed_part(client):
    payload = (b'--b\r\nContent-Disposition: form-data; name="files"; filename="first.png"\r\n\r\n'
               + image_bytes()
               + b'\r\n--b\r\nContent-Disposition: form-data; name="files"; filename="unfinished.png"\r\n\r\n')
    response = client.post("/api/v1/media", content=payload,
                           headers={"Content-Type": "multipart/form-data; boundary=b"})
    assert response.status_code == 400
    assert client.get("/api/v1/media").json() == []


def test_import_rejects_another_upload_without_waiting(client):
    lock = client.app.state.upload_lock
    client.portal.call(lock.acquire)
    try:
        response = client.post("/api/v1/media", files={"files": ("test.png", image_bytes())})
        assert response.status_code == 409
    finally:
        client.portal.call(lock.release)


def test_batch_import_and_duplicate_rollback(client, data_dir):
    red, green, blue = (image_bytes(color=color) for color in ("red", "green", "blue"))
    first = client.post("/api/v1/media", files=[
        ("files", ("red", red)), ("files", ("green", green)),
    ])
    assert first.status_code == 201, first.text
    ids = [item["id"] for item in first.json()]
    assert len(set(ids)) == 2

    bad_batch = client.post("/api/v1/media", files=[
        ("files", ("blue", blue)), ("files", ("broken", b"broken")),
    ])
    duplicate_batch = client.post("/api/v1/media", files=[
        ("files", ("blue", blue)), ("files", ("duplicate", red)),
    ])
    internal_duplicate = client.post("/api/v1/media", files=[
        ("files", ("blue", blue)), ("files", ("same blue", blue)),
    ])
    assert [bad_batch.status_code, duplicate_batch.status_code, internal_duplicate.status_code] == [415, 409, 409]
    assert [item["id"] for item in client.get("/api/v1/media").json()] == ids
    assert len(list((data_dir / "media").iterdir())) == 2
    assert len(list((data_dir / "thumbnails").iterdir())) == 2
    assert client.get("/api/v1/media?limit=1&offset=1").json()[0]["id"] == ids[1]


def test_import_limits_individual_and_cumulative_sizes(tmp_path):
    contents = [image_bytes(color=color) for color in ("red", "blue")]
    size = max(map(len, contents))
    settings = Settings(data_dir=tmp_path, max_file_bytes=size, max_batch_bytes=size + 3)
    with TestClient(create_app(settings)) as client:
        assert upload(client, "oversize.png", b"a" * (size + 1)).status_code == 413
        response = client.post("/api/v1/media", files=[
            ("files", ("red.png", contents[0])), ("files", ("blue.png", contents[1])),
        ])
        assert response.status_code == 413
        assert client.get("/api/v1/media").json() == []


def test_import_bounds_chunked_request_body(tmp_path):
    settings = Settings(data_dir=tmp_path, max_file_bytes=128, max_batch_bytes=128)
    with TestClient(create_app(settings)) as client:
        content = iter([b"--x\r\nContent-Disposition: form-data; name=\"files\"; filename=\"file\"\r\n\r\n",
                        b"z" * 70000, b"\r\n--x--\r\n"])
        response = client.post("/api/v1/media", headers={
            "Content-Type": "multipart/form-data; boundary=x",
        }, content=content)
        assert response.status_code == 413, response.text
        assert client.get("/api/v1/media").json() == []


def test_disk_usage_and_insufficient_disk(client, monkeypatch):
    usage = client.get("/api/v1/media/disk")
    assert usage.status_code == 200
    usage = usage.json()
    assert 0 < usage["total_bytes"] and 0 <= usage["free_bytes"] <= usage["total_bytes"]
    assert usage["used_bytes"] >= 0
    monkeypatch.setattr(MediaLibrary, "disk_usage", lambda self: {"free_bytes": 1})
    assert upload(client, "test.png", image_bytes()).status_code == 507


def test_failed_atomic_publication_removes_file_and_row(client, data_dir, monkeypatch):
    original = os.replace

    def replace(source, target):
        if target.parent.name == "thumbnails":
            raise OSError(errno.ENOSPC, "disk full")
        original(source, target)

    monkeypatch.setattr("picarousel.media.os.replace", replace)
    assert upload(client, "test.png", image_bytes()).status_code == 507
    assert client.get("/api/v1/media").json() == []
    assert list((data_dir / "media").iterdir()) == []
    assert list((data_dir / "thumbnails").iterdir()) == []
    assert list((data_dir / ".staging").iterdir()) == []


def test_delete_unused_preserves_playlist_and_priority_references(client, data_dir):
    items = [
        upload(client, f"{color}.png", image_bytes(color=color)).json()[0]
        for color in ("red", "green", "blue", "yellow")
    ]
    linked, priority, unused, single = (item["id"] for item in items)
    playlist = {"name": "Inactive", "items": [{"media_id": linked, "enabled": False}]}
    assert client.post("/api/v1/playlists", json=playlist).status_code == 201
    assert client.post("/api/v1/player/priority", json={"media_id": priority}).status_code == 200
    assert client.delete(f"/api/v1/media/{linked}").status_code == 409
    assert client.delete(f"/api/v1/media/{priority}").status_code == 409
    assert client.delete(f"/api/v1/media/{single}").json() == {"ids": [single]}
    assert client.delete(f"/api/v1/media/{single}").status_code == 404
    assert client.delete("/api/v1/media/unused").json() == {"ids": [unused]}
    assert client.get(items[2]["thumbnail_url"]).status_code == 404
    assert not (data_dir / "media" / f"{unused}.png").exists()
    assert client.post("/api/v1/player/commands/finish-priority").status_code == 200
    assert client.delete("/api/v1/media/unused").json() == {"ids": [priority]}
    reimported, = upload(client, "new.png", image_bytes(color="yellow")).json()
    assert reimported["id"] > single


def test_concurrent_duplicate_import_commits_once(tmp_path):
    settings = Settings(data_dir=tmp_path)
    catalog = Catalog(tmp_path)
    catalog.initialize()
    library = MediaLibrary(catalog, settings)
    content = image_bytes()

    def attempt():
        try:
            return library.import_files([Upload("same.png", io.BytesIO(content), len(content))])[0]["id"]
        except DomainError as error:
            return error.status

    with ThreadPoolExecutor(2) as threads:
        assert sorted(threads.map(lambda _: attempt(), range(2))) == [1, 409]
    assert len(list(catalog.media_dir.iterdir())) == 1


def test_startup_recovers_interrupted_publication_and_delete(data_dir):
    settings = Settings(data_dir=data_dir)
    catalog = Catalog(data_dir)
    catalog.initialize()
    (catalog.media_dir / "42.png").write_bytes(b"orphan after rename")
    (catalog.thumbnail_dir / "42.jpg").write_bytes(b"orphan thumbnail")
    unfinished = catalog.staging_dir / "import-interrupted"
    unfinished.mkdir()
    (unfinished / "file.part").write_bytes(b"incomplete")
    (catalog.media_dir / "notes.txt").write_text("outside the storage namespace")
    with TestClient(create_app(settings)):
        assert sorted(path.name for path in catalog.media_dir.iterdir()) == ["notes.txt"]
        assert list(catalog.thumbnail_dir.iterdir()) == []
        assert list(catalog.staging_dir.iterdir()) == []
        recovered, = (data_dir / ".recovered").iterdir()
        assert (recovered / "media" / "42.png").read_bytes() == b"orphan after rename"
        assert (recovered / "thumbnails" / "42.jpg").read_bytes() == b"orphan thumbnail"


def test_migration_retains_v1_order_urls_and_deduplication(data_dir):
    data_dir.mkdir()
    (data_dir / "media").mkdir()
    content = image_bytes("JPEG")
    (data_dir / "media" / "7.jpg").write_bytes(content)
    with closing(sqlite3.connect(data_dir / "catalog.sqlite3")) as connection, connection:
        connection.execute("CREATE TABLE media (id INTEGER PRIMARY KEY, name TEXT, format TEXT, position INTEGER)")
        connection.executemany("INSERT INTO media VALUES (?, ?, ?, ?)", [
            (7, "Jpeg ancien", "jpg", 5), (4, "WebM ancien", "webm", 15),
        ])
        connection.execute("PRAGMA user_version = 1")
    with TestClient(create_app(Settings(data_dir=data_dir))) as client:
        assert [item["id"] for item in client.get("/api/v1/playlist").json()["items"]] == [7, 4]
        assert client.get("/api/v1/media/7").content == content
        assert upload(client, "duplicate.jpg", content).status_code == 409
        assert client.get("/api/v1/media/7/thumbnail").status_code == 404
        assert client.get("/api/v1/media/4").status_code == 404
        assert upload(client, "new.png", image_bytes()).json()[0]["id"] > 7
    with closing(sqlite3.connect(data_dir / "catalog.sqlite3")) as connection:
        assert connection.execute("PRAGMA user_version").fetchone()[0] == 7
        assert connection.execute("PRAGMA foreign_key_check").fetchall() == []


def test_v5_migration_keeps_existing_media_public(data_dir):
    from picarousel.catalog import ADMIN_SCHEMA, SCHEMA

    catalog = Catalog(data_dir)
    catalog.prepare_directories()
    with closing(sqlite3.connect(catalog.database_path)) as connection, connection:
        for statement in (*SCHEMA, *ADMIN_SCHEMA):
            connection.execute(statement)
        connection.execute("ALTER TABLE playlists ADD COLUMN edit_revision INTEGER NOT NULL DEFAULT 0")
        connection.execute("INSERT INTO media (id, name, format) VALUES (9, 'Affiche', 'png')")
        connection.execute("INSERT INTO playlist_items (playlist_id, media_id, position, enabled) VALUES (1, 9, 0, 1)")
        connection.execute("PRAGMA user_version = 5")
    image = image_bytes()
    catalog.media_path(9, "png").write_bytes(image)
    with TestClient(create_app(Settings(data_dir=data_dir))) as client:
        item, = client.get("/api/v1/playlist").json()["items"]
        assert item["id"] == 9 and not item["wifi_qr"]
        assert client.get(item["url"]).content == image


def test_v6_migration_keeps_each_playlists_framing(data_dir):
    from picarousel.catalog import ADMIN_SCHEMA, SCHEMA

    catalog = Catalog(data_dir)
    catalog.prepare_directories()
    with closing(sqlite3.connect(catalog.database_path)) as connection, connection:
        for statement in (*SCHEMA, *ADMIN_SCHEMA):
            connection.execute(statement)
        connection.execute("ALTER TABLE playlists ADD COLUMN edit_revision INTEGER NOT NULL DEFAULT 0")
        connection.execute("ALTER TABLE media ADD COLUMN wifi_qr INTEGER NOT NULL DEFAULT 0")
        connection.execute("CREATE TABLE wifi_enrollment (id INTEGER PRIMARY KEY CHECK (id = 1), digest TEXT NOT NULL)")
        connection.execute("UPDATE playlists SET fit = 'cover' WHERE id = 1")
        connection.execute("INSERT INTO playlists (id, name, mode, transition, fit) VALUES (2, 'Autre', 'sequential', 'cut', 'stretch')")
        connection.execute("INSERT INTO media (id, name, format) VALUES (9, 'Affiche', 'png')")
        connection.executemany("""
            INSERT INTO playlist_items (playlist_id, media_id, position, enabled) VALUES (?, 9, 0, 1)
        """, [(1,), (2,)])
        connection.execute("PRAGMA user_version = 6")
    catalog.media_path(9, "png").write_bytes(image_bytes())
    with TestClient(create_app(Settings(data_dir=data_dir))) as client:
        for playlist_id, fit in [(1, "cover"), (2, "stretch")]:
            item, = client.get(f"/api/v1/playlists/{playlist_id}").json()["items"]
            assert (item["media_id"], item["fit"], item["display_format"]) == (9, fit, "a4-portrait")
        item, = client.get("/api/v1/playlist").json()["items"]
        assert (item["fit"], item["display_format"]) == ("cover", "a4-portrait")
