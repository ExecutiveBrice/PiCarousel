import asyncio
import importlib.util
import sqlite3
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from fastapi.testclient import TestClient

from conftest import TEST_KEY, image_bytes
from picarousel.administration import LocalSystem
from picarousel.app import create_app
from picarousel.catalog import Catalog
from picarousel.config import Settings
from picarousel.resilience import ClockTrust


def seed(client, auth, *, scheduled=False):
    first, second = client.post("/api/v1/media", headers=auth, files=[
        ("files", ("1.png", image_bytes(color="red"))),
        ("files", ("2.png", image_bytes(color="black"))),
    ]).json()
    item = {"media_id": second["id"]}
    if scheduled:
        item["starts_at"] = "2024-01-01T00:00:00Z"
    result = client.post("/api/v1/playlists", headers=auth, json={
        "name": "Secours", "items": [{"media_id": first["id"]}, item],
    }).json()
    client.post(f"/api/v1/playlists/{result['id']}/activate", headers=auth)
    return first, second, result


def test_playback_continues_from_static_data_after_catalog_lost(kiosk_client, data_dir, auth):
    first, second, _ = seed(kiosk_client, auth, scheduled=True)
    (data_dir / "catalog.sqlite3").rename(data_dir / "inaccessible.sqlite3")
    assert kiosk_client.get("/api/v1/health").status_code == 503
    diagnostic = kiosk_client.get("/api/v1/settings/diagnostic", headers=auth).json()
    assert not diagnostic["catalog_ready"] and diagnostic["fallback_available"]
    fallback = kiosk_client.get("/api/v1/kiosk/fallback").json()
    assert [entry["id"] for entry in fallback["queue"]] == [first["id"]]
    result = kiosk_client.get(fallback["queue"][0]["local_url"])
    assert result.content == image_bytes(color="red")
    assert kiosk_client.get(f"/api/v1/kiosk/local-media/{second['id']}.png").status_code == 200
    assert kiosk_client.get("/api/v1/kiosk/local-media/1.sqlite3").status_code == 422


def test_degraded_boot_keeps_diagnostic_available(tmp_path, auth, monkeypatch):
    def fail(_):
        raise sqlite3.DatabaseError("mock damaged catalog")

    monkeypatch.setattr(Catalog, "initialize", fail)
    with TestClient(create_app(Settings(data_dir=tmp_path, api_key=TEST_KEY))) as client:
        assert client.get("/api/v1/settings/diagnostic", headers=auth).json()["catalog_ready"] is False
        assert client.get("/api/v1/health").status_code == 503
        assert client.get("/player").status_code == 200


def test_reboot_with_missing_database_preserves_manifest_and_media(tmp_path, auth):
    settings = Settings(data_dir=tmp_path, api_key=TEST_KEY)
    with TestClient(create_app(settings), base_url="http://127.0.0.1", client=("127.0.0.1", 1234)) as client:
        first, _, _ = seed(client, auth)
    database = tmp_path / "catalog.sqlite3"
    database.rename(tmp_path / "detached.sqlite3")
    manifest = tmp_path / "kiosk-fallback.json"
    expected = manifest.read_bytes()
    draft = tmp_path / ".staging/import-interrompu"
    draft.mkdir()
    (draft / "0.part").write_bytes(b"partial")

    with TestClient(create_app(settings), base_url="http://127.0.0.1", client=("127.0.0.1", 1234)) as client:
        assert client.get("/api/v1/health").status_code == 503
        assert client.get(f"/api/v1/kiosk/local-media/{first['id']}.png").status_code == 200
        assert manifest.read_bytes() == expected
        assert not database.exists()
        assert not draft.exists()


def test_read_only_storage_blocks_import_but_auto_advance_avoids_writes(kiosk_client, auth, monkeypatch):
    first, second, _ = seed(kiosk_client, auth)
    playback = kiosk_client.app.state.playback
    initial = playback.state()
    manifest = kiosk_client.app.state.fallback.path.stat().st_mtime_ns
    monkeypatch.setattr(Catalog, "readonly", lambda _: True)
    def no_write(_):
        raise AssertionError("Une avance normale ne doit pas écrire sur la SD.")
    monkeypatch.setattr(Catalog, "write", no_write)
    next_media = kiosk_client.post("/api/v1/kiosk/advance",
        headers={"X-PiCarousel-Kiosk": "1"}, json={"playback_id": initial.playback_id})
    assert next_media.status_code == 200 and next_media.json()["media"]["id"] == second["id"]
    assert playback.state().media.id == second["id"] != first["id"]
    assert kiosk_client.app.state.fallback.path.stat().st_mtime_ns == manifest
    assert kiosk_client.post("/api/v1/media", headers=auth, files={"files": ("test.png", image_bytes())}).status_code == 503


def test_disk_reserve_and_thermal_protection_precede_import(client, auth, monkeypatch):
    settings = client.app.state.settings
    monkeypatch.setattr(client.app.state.library, "disk_usage", lambda: {
        "free_bytes": settings.disk_reserve_bytes, "total_bytes": 10**9, "used_bytes": 10**8,
    })
    request = {"files": ("test.png", image_bytes())}
    rejected = client.post("/api/v1/media", headers=auth, files=request)
    assert rejected.status_code == 507
    monkeypatch.setattr("picarousel.api.temperature", lambda: 82)
    rejected = client.post("/api/v1/media", headers=auth, files=request)
    assert rejected.status_code == 503 and "surchauffe" in rejected.json()["detail"]
    assert client.get("/api/v1/settings/diagnostic", headers=auth).json()["thermal_warning"] is True


def test_changes_from_two_admins_do_not_overwrite_newer_playlist(client, auth):
    _, _, playlist = seed(client, auth)
    revision = playlist["edit_revision"]
    target = f"/api/v1/playlists/{playlist['id']}"
    data = {"name": "Premier", "edit_revision": revision}
    first = client.put(target, headers=auth, json=data)
    stale = client.put(target, headers=auth, json={**data, "name": "Ancien formulaire"})
    assert first.json()["edit_revision"] == revision + 1 and stale.status_code == 409
    assert client.get(target, headers=auth).json()["name"] == "Premier"


def test_untrusted_clock_omits_scheduled_entries_then_manual_clock_enables_them(client, auth, monkeypatch):
    first, second, _ = seed(client, auth, scheduled=True)
    clock = client.app.state.clock
    monkeypatch.setattr(clock, "boot_id", "mock-boot")
    monkeypatch.setattr("picarousel.resilience.read_optional", lambda _: "")
    monkeypatch.setattr(Path, "exists", lambda path: False if str(path).startswith("/run/systemd/timesync/") else
                        original_exists(path))
    original = client.get("/api/v1/player/state", headers=auth).json()
    assert not original["clock_trusted"] and [entry["id"] for entry in original["queue"]] == [first["id"]]
    calls = []
    monkeypatch.setattr(LocalSystem, "hotspot_exchange", staticmethod(
        lambda operation, **data: calls.append((operation, data)) or {}
    ))
    stamp = datetime.now(UTC)
    result = client.put("/api/v1/settings/clock", headers=auth, json={"datetime": stamp.isoformat()})
    assert result.status_code == 200 and result.json()["trusted"]
    assert calls == [("set-clock", {"epoch": int(stamp.timestamp())})]
    assert [entry["id"] for entry in client.get("/api/v1/player/state", headers=auth).json()["queue"]] == [
        first["id"], second["id"],
    ]


original_exists = Path.exists


def test_manual_clock_confirmation_expires_across_boots(tmp_path, monkeypatch):
    monkeypatch.setattr("picarousel.resilience.read_optional", lambda path: path.read_text() if path.exists() and
                        path.parent == tmp_path else "")
    real_exists = Path.exists
    monkeypatch.setattr(Path, "exists", lambda path: False if str(path).startswith("/run/systemd/timesync/") else real_exists(path))
    now = datetime.now(UTC)
    guard = ClockTrust(tmp_path, boot_id="old")
    guard.confirm(int(now.timestamp()))
    assert ClockTrust(tmp_path, boot_id="old").trusted(now)
    assert not ClockTrust(tmp_path, boot_id="new").trusted(now)
    assert not guard.trusted(datetime(1970, 1, 1, tzinfo=UTC))


@pytest.mark.parametrize("timeout", [False, True])
def test_interrupted_large_multipart_closes_temporary_file(client, auth, monkeypatch, timeout):
    from starlette import formparsers

    spooled = []
    original = formparsers.SpooledTemporaryFile

    def track(*args, **kwargs):
        handle = original(*args, **kwargs)
        spooled.append(handle)
        return handle

    monkeypatch.setattr(formparsers, "SpooledTemporaryFile", track)
    if timeout:
        app_state = client.app.state
        monkeypatch.setattr(app_state, "settings", app_state.settings.model_copy(update={"upload_timeout_seconds": 1}))

    async def interrupted():
        body = [{
            "type": "http.request",
            "body": b'--p\r\nContent-Disposition: form-data; name="files"; filename="part.mp4"\r\n\r\n'
                    + b"x" * (2 * 1024 * 1024),
            "more_body": True,
        }, {"type": "http.disconnect"}]
        observed = []

        async def receive():
            if timeout and len(body) == 1:
                await asyncio.sleep(10)
            return body.pop(0)

        async def send(message):
            observed.append(message)

        await client.app({
            "type": "http", "method": "POST", "scheme": "http", "path": "/api/v1/media",
            "root_path": "", "query_string": b"", "headers": [
                (b"x-api-key", auth["X-API-Key"].encode()),
                (b"content-type", b"multipart/form-data; boundary=p"),
            ],
            "client": ("192.168.4.4", 1234), "server": ("testserver", 80),
        }, receive, send)
        return observed

    received = client.portal.call(interrupted)
    assert received[0]["status"] == (408 if timeout else 400)
    assert spooled and all(item.closed for item in spooled)
    assert client.get("/api/v1/media", headers=auth).json() == []


@pytest.mark.parametrize("chromium_crashed", [False, True])
def test_watchdog_exits_on_a_frozen_or_stopped_browser(monkeypatch, chromium_crashed):
    path = Path(__file__).resolve().parents[1] / "scripts/kiosk_watchdog.py"
    spec = importlib.util.spec_from_file_location("kiosk_watchdog", path)
    watchdog = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(watchdog)
    server, child = Mock(), Mock()
    server.__enter__ = Mock(return_value=server)
    server.__exit__ = Mock(return_value=False)
    server.server_port = 12345
    child.poll.return_value = 4 if chromium_crashed else None
    child.returncode = 4 if chromium_crashed else None
    spawn = Mock(return_value=child)
    monkeypatch.setattr(watchdog, "PulseServer", lambda *_: server)
    monkeypatch.setattr(watchdog, "subprocess", SimpleNamespace(Popen=spawn))
    monkeypatch.setattr(watchdog, "signal", SimpleNamespace(signal=Mock(), SIGTERM=15, SIGINT=2))
    monkeypatch.setattr(watchdog, "time", SimpleNamespace(monotonic=Mock(side_effect=[100, 189.9, 190])))
    assert watchdog.supervise(["chromium"]) == (4 if chromium_crashed else 1)
    assert spawn.call_args.args[0][-1].startswith("http://127.0.0.1/player#pulse=12345&token=")
    assert server.handle_request.call_count == (0 if chromium_crashed else 2)
    assert child.terminate.called != chromium_crashed
