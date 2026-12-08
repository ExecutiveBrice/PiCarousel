import json
from datetime import UTC, datetime, timedelta
from io import BytesIO

import pytest
from fastapi.testclient import TestClient

from conftest import image_bytes
from picarousel import releases
from picarousel.administration import BOOT_ID, UPDATE_PUBLIC_KEY, UPDATE_STATUS, LocalSystem
from picarousel.app import create_app
from picarousel.config import UPDATE_INBOX, Settings


@pytest.mark.parametrize(("body", "latest", "available"), [
    (b'{"tag_name":"v1.10.0"}', "1.10.0", True),
    (b'{"tag_name":"1.9.0"}', "1.9.0", False),
    (b'{"tag_name":"v1.8.9"}', "1.8.9", False),
    (b'{"tag_name":"v2.0.0-rc.1"}', None, False),
    (b"invalid JSON", None, False),
    (None, None, False),
])
def test_available_update_compares_github_release_without_network(client, monkeypatch, body, latest, available):
    def open_release(request, *, timeout):
        assert request.full_url == "https://api.github.com/repos/ExecutiveBrice/PiCarousel/releases/latest"
        assert timeout == 3
        if body is None:
            raise TimeoutError
        return BytesIO(body)

    monkeypatch.setattr(releases, "__version__", "1.9.0")
    monkeypatch.setattr(releases, "urlopen", open_release)
    response = client.get("/api/v1/system/update/available")
    assert response.status_code == 200
    assert response.headers["cache-control"] == "no-store"
    assert response.json() == {
        "installed_version": "1.9.0", "latest_version": latest, "update_available": available,
    }


def test_settings_update_default_and_output_expires(client, monkeypatch):
    stamp = [datetime(2026, 11, 25, tzinfo=UTC)]
    monkeypatch.setattr(client.app.state.playback, "clock", lambda: stamp[0])
    settings = {"orientation": "portrait", "duration_seconds": 18, "transition": "slide", "fit": "cover"}
    assert client.put("/api/v1/settings/display", json=settings).json() == settings
    media = client.post("/api/v1/media", files={"files": ("image.png", image_bytes())}).json()[0]
    playlist = client.post("/api/v1/playlists", json={
        "name": "Nouveau", "items": [{"media_id": media["id"]}],
    }).json()
    assert (playlist["transition"], playlist["fit"]) == ("slide", "cover")
    client.post(f"/api/v1/playlists/{playlist['id']}/activate")
    output = client.put("/api/v1/player/output", json={"volume": 37, "blackout_seconds": 60}).json()
    assert (output["volume"], output["blackout"], output["duration_seconds"], output["orientation"]) == (
        37, True, 18, "portrait",
    )
    assert output["refresh_at"] == "2026-11-25T00:01:00Z"
    stamp[0] += timedelta(seconds=60)
    assert not client.get("/api/v1/player/state").json()["blackout"]
    assert client.put("/api/v1/player/output", json={"volume": 101}).status_code == 422


def test_dashboard_reports_actual_frame_independently_of_playlist(kiosk_client):
    media = kiosk_client.post("/api/v1/media", files={"files": ("a.png", image_bytes())}).json()[0]
    report = kiosk_client.post("/api/v1/kiosk/report", headers={"X-PiCarousel-Kiosk": "1"}, json={
        "media_id": media["id"], "status": "paused",
    })
    assert report.status_code == 204
    state = kiosk_client.get("/api/v1/player/state").json()
    assert state["media"] is None
    assert state["displayed"]["media"]["id"] == media["id"]
    assert state["displayed"]["status"] == "paused"


def test_hotspot_stages_only_ap_profile_and_does_not_expose_password(tmp_path, monkeypatch):
    calls = []

    def exchange(operation, **fields):
        calls.append((operation, fields))
        return {"ssid": fields.get("ssid", "PiCarousel"), "phase": "queued", "trial_id": "0" * 16}

    monkeypatch.setattr(LocalSystem, "hotspot_exchange", staticmethod(exchange))
    monkeypatch.setattr(LocalSystem, "run", staticmethod(lambda *args: ""))
    with TestClient(create_app(Settings(data_dir=tmp_path, manage_system=True))) as client:
        rejected = client.put("/api/v1/settings/hotspot", json={"ssid": "Wi-Fi", "password": "short"})
        assert rejected.status_code == 422 and '"short"' not in rejected.text
        response = client.put("/api/v1/settings/hotspot", json={
            "ssid": "Écran invité", "password": "mot-de-passe-test",
        })
        assert response.status_code == 200 and "mot-de-passe-test" not in response.text
        assert response.json()["trial_id"] == "0" * 16
        assert calls == [("confirmed-credentials", {}), ("configure", {"ssid": "Écran invité", "password": "mot-de-passe-test"})]
        confirmed = client.post("/api/v1/settings/hotspot/confirm", json={"trial_id": "0" * 16})
        assert confirmed.status_code == 200
        assert calls[-2:] == [("confirm", {"trial_id": "0" * 16}), ("confirmed-credentials", {})]
        renamed = client.put("/api/v1/settings/hostname", json={"hostname": "PICA-TEST"})
        assert renamed.json() == {"hostname": "pica-test"}


def test_system_management_disabled_and_dashboard_headers(client):
    assert client.put("/api/v1/settings/hostname", json={"hostname": "pi-local"}).status_code == 503
    assert client.get("/api/v1/system/update").json()["phase"] == "unavailable"
    assert client.post("/api/v1/system/update").status_code == 503
    response = client.get("/")
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"


def test_web_update_uses_fixed_unit_and_reports_reboot(tmp_path, monkeypatch):
    calls = []
    files = {}
    active = "inactive"
    digest = "a" * 64
    payload = b"package"
    inbox = tmp_path / UPDATE_INBOX

    def run(*command):
        calls.append(command)
        if command[1] == "show":
            return f"LoadState=loaded\nActiveState={active}"
        assert inbox.read_bytes() == payload
        return ""

    monkeypatch.setattr(LocalSystem, "run", staticmethod(run))
    monkeypatch.setattr("picarousel.administration.read_text", lambda path: files.get(path, ""))
    with TestClient(create_app(Settings(data_dir=tmp_path, manage_system=True))) as client:
        url = "/api/v1/system/update"
        assert client.get(url).json()["phase"] == "unconfigured"
        files[UPDATE_PUBLIC_KEY] = "test-key"
        assert client.get(url).json()["phase"] == "idle"
        assert client.post(url, headers={"Origin": "https://ailleurs.test"}).status_code == 403
        assert client.post(url).status_code == 415
        headers = {"Content-Type": "application/octet-stream"}
        assert client.post(url, headers={**headers, "Content-Length": "100"}, content=payload).status_code == 400
        assert not inbox.exists()
        response = client.post(url, headers=headers, content=payload)
        assert response.status_code == 202
        assert response.json()["phase"] == "verifying"
        assert calls[-1] == ("systemctl", "--no-ask-password", "start", "picarousel-update.service")
        files[UPDATE_STATUS] = json.dumps({"phase": "installing", "package_digest": digest})
        active = "active"
        assert client.get(url).json()["phase"] == "installing"
        assert client.post(url, headers=headers, content=payload).status_code == 409
        active = "failed"
        assert client.get(url).json()["error"] == "interrupted"
        active = "inactive"
        files[UPDATE_STATUS] = json.dumps({"phase": "rebooting", "package_digest": digest, "boot_id": "previous"})
        files[BOOT_ID] = "previous"
        assert client.get(url).json()["phase"] == "rebooting"
        files[BOOT_ID] = "new"
        assert client.get(url).json() == {"phase": "updated", "package_digest": digest, "error": None}


def test_online_update_shares_busy_state_and_only_sends_secret_to_helper(tmp_path, monkeypatch):
    active = "inactive"
    commands = []
    requests = []

    def run(*command):
        commands.append(command)
        if command[1] == "show":
            return f"LoadState=loaded\nActiveState=inactive\n\nLoadState=loaded\nActiveState={active}"
        return ""

    def exchange(operation, **fields):
        requests.append((operation, fields))
        return {}

    files = {UPDATE_PUBLIC_KEY: "test-key"}
    monkeypatch.setattr(LocalSystem, "run", staticmethod(run))
    monkeypatch.setattr(LocalSystem, "hotspot_exchange", staticmethod(exchange))
    monkeypatch.setattr("picarousel.administration.read_text", lambda path: files.get(path, ""))
    with TestClient(create_app(Settings(data_dir=tmp_path, manage_system=True))) as client:
        url = "/api/v1/system/update"
        requests.clear()
        options = {"ssid": "Wi-Fi maison", "password": "un mot de passe"}
        assert client.post(f"{url}/online", json=options, headers={"Origin": "https://ailleurs.test"}).status_code == 403
        response = client.post(f"{url}/online", json=options)
        assert response.status_code == 202
        assert response.json()["phase"] == "checking"
        assert options["password"] not in response.text
        assert requests == [("configure-uplink", options)]
        assert commands[-1] == ("systemctl", "--no-ask-password", "start", "picarousel-update-online.service")
        files[UPDATE_STATUS] = json.dumps({"phase": "downloading"})
        active = "active"
        assert client.get(url).json()["phase"] == "downloading"
        assert client.post(f"{url}/online").status_code == 409
        assert client.post(url, content=b"test", headers={"Content-Type": "application/octet-stream"}).status_code == 409
        active = "failed"
        assert client.get(url).json()["error"] == "interrupted"


def test_linux_dashboard_metrics_are_measured_without_external_services(tmp_path, monkeypatch):
    data = {
        "/proc/stat": "cpu  20 0 10 70 0 0 0 0",
        "/proc/meminfo": "MemTotal: 1024 kB\nMemAvailable: 256 kB",
        "/proc/uptime": "3960.0 0.0",
        "/sys/class/thermal/thermal_zone0/temp": "42125",
        "/etc/hostname": "pi-local",
    }
    monkeypatch.setattr("picarousel.administration.read_text", lambda path: data.get(path, ""))
    system = LocalSystem(Settings(data_dir=tmp_path))
    first = system.status()
    assert first.cpu_percent is None
    assert (first.temperature_c, first.memory_percent, first.uptime_seconds, first.hostname) == (
        42.125, 75.0, 3960, "pi-local",
    )
    data["/proc/stat"] = "cpu  35 0 15 90 0 0 0 0"
    assert system.status().cpu_percent == 50.0
