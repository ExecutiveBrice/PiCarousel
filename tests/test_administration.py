from datetime import UTC, datetime, timedelta

from fastapi.testclient import TestClient

from conftest import TEST_KEY, image_bytes
from picarousel.administration import LocalSystem, key_digest
from picarousel.app import create_app
from picarousel.config import Settings


def test_generated_keys_are_usable_read_once_and_revocable(client, auth):
    assert client.get("/api/v1/settings/api-keys").status_code == 401
    created = client.post("/api/v1/settings/api-keys", headers=auth, json={"name": "Intégration"})
    assert created.status_code == 201
    result = created.json()
    key = result.pop("key")
    assert created.headers["cache-control"] == "no-store"
    with client.app.state.catalog.read() as connection:
        assert connection.execute("SELECT digest FROM api_keys").fetchone()[0] == key_digest(key)
    assert client.get("/api/v1/settings/api-keys", headers=auth).json() == [result]
    integration = {"X-API-Key": key}
    assert client.get("/api/v1/system/status", headers=integration).status_code == 200
    assert client.get("/api/v1/settings/display", headers=integration).status_code == 403
    assert client.delete(f"/api/v1/settings/api-keys/{result['id']}", headers=auth).status_code == 204
    assert client.get("/api/v1/system/status", headers=integration).status_code == 401


def test_settings_update_default_and_output_expires(client, auth, monkeypatch):
    stamp = [datetime(2026, 11, 25, tzinfo=UTC)]
    monkeypatch.setattr(client.app.state.playback, "clock", lambda: stamp[0])
    settings = {"orientation": "portrait", "duration_seconds": 18, "transition": "slide", "fit": "cover"}
    assert client.put("/api/v1/settings/display", headers=auth, json=settings).json() == settings
    media = client.post("/api/v1/media", headers=auth, files={"files": ("image.png", image_bytes())}).json()[0]
    playlist = client.post("/api/v1/playlists", headers=auth, json={
        "name": "Nouveau", "items": [{"media_id": media["id"]}],
    }).json()
    assert (playlist["transition"], playlist["fit"]) == ("slide", "cover")
    client.post(f"/api/v1/playlists/{playlist['id']}/activate", headers=auth)
    output = client.put("/api/v1/player/output", headers=auth, json={"volume": 37, "blackout_seconds": 60}).json()
    assert (output["volume"], output["blackout"], output["duration_seconds"], output["orientation"]) == (
        37, True, 18, "portrait",
    )
    assert output["refresh_at"] == "2026-11-25T00:01:00Z"
    stamp[0] += timedelta(seconds=60)
    assert not client.get("/api/v1/player/state", headers=auth).json()["blackout"]
    assert client.put("/api/v1/player/output", headers=auth, json={"volume": 101}).status_code == 422


def test_dashboard_reports_actual_frame_independently_of_playlist(kiosk_client, auth):
    media = kiosk_client.post("/api/v1/media", headers=auth, files={"files": ("a.png", image_bytes())}).json()[0]
    report = kiosk_client.post("/api/v1/kiosk/report", headers={"X-PiCarousel-Kiosk": "1"}, json={
        "media_id": media["id"], "status": "paused",
    })
    assert report.status_code == 204
    state = kiosk_client.get("/api/v1/player/state", headers=auth).json()
    assert state["media"] is None
    assert state["displayed"]["media"]["id"] == media["id"]
    assert state["displayed"]["status"] == "paused"


def test_hotspot_stages_only_ap_profile_and_does_not_expose_password(tmp_path, auth, monkeypatch):
    calls = []

    def exchange(operation, **fields):
        calls.append((operation, fields))
        return {"ssid": fields.get("ssid", "PiCarousel"), "phase": "queued", "trial_id": "0" * 16}

    monkeypatch.setattr(LocalSystem, "hotspot_exchange", staticmethod(exchange))
    monkeypatch.setattr(LocalSystem, "run", staticmethod(lambda *args: ""))
    with TestClient(create_app(Settings(data_dir=tmp_path, api_key=TEST_KEY, manage_system=True))) as client:
        rejected = client.put("/api/v1/settings/hotspot", headers=auth, json={"ssid": "Wi-Fi", "password": "short"})
        assert rejected.status_code == 422 and '"short"' not in rejected.text
        response = client.put("/api/v1/settings/hotspot", headers=auth, json={
            "ssid": "Écran invité", "password": "mot-de-passe-test",
        })
        assert response.status_code == 200 and "mot-de-passe-test" not in response.text
        assert response.json()["trial_id"] == "0" * 16
        assert calls == [("confirmed-credentials", {}), ("configure", {"ssid": "Écran invité", "password": "mot-de-passe-test"})]
        confirmed = client.post("/api/v1/settings/hotspot/confirm", headers=auth, json={"trial_id": "0" * 16})
        assert confirmed.status_code == 200
        assert calls[-2:] == [("confirm", {"trial_id": "0" * 16}), ("confirmed-credentials", {})]
        renamed = client.put("/api/v1/settings/hostname", headers=auth, json={"hostname": "PICA-TEST"})
        assert renamed.json() == {"hostname": "pica-test"}


def test_system_management_disabled_and_dashboard_headers(client, auth):
    assert client.put("/api/v1/settings/hostname", headers=auth, json={"hostname": "pi-local"}).status_code == 503
    response = client.get("/")
    assert "frame-ancestors 'none'" in response.headers["content-security-policy"]
    assert response.headers["cache-control"] == "no-store"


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
