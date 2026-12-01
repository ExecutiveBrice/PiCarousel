import pytest
from starlette.websockets import WebSocketDisconnect

from conftest import image_bytes


def test_admin_can_read_system_settings_without_credentials(client):
    for path in ("/media", "/system/status", "/settings/display", "/settings/hotspot", "/settings/clock"):
        response = client.get("/api/v1" + path)
        assert response.status_code == 200
        assert response.headers["cache-control"] == "no-store"


def test_external_websocket_rejects_cross_origin(client):
    with pytest.raises(WebSocketDisconnect) as error, client.websocket_connect(
        "/api/v1/events", headers={"Origin": "https://other.invalid"}
    ):
        pytest.fail("La connexion WebSocket interorigine aurait dû être refusée")
    assert error.value.code == 1008


def test_admin_rejects_cross_origin_mutations_and_does_not_enable_cors(client):
    endpoint = "/api/v1/player/commands/pause"
    origin = {"Origin": "https://other.invalid"}
    assert client.post(endpoint, headers=origin).status_code == 403
    preflight = client.options(endpoint, headers={**origin, "Access-Control-Request-Method": "POST"})
    assert "access-control-allow-origin" not in preflight.headers
    assert client.post(endpoint, headers={"Origin": "http://testserver"}).status_code == 200


def test_kiosk_rejects_remote_clients(client):
    assert client.get("http://127.0.0.1/api/v1/kiosk/state").status_code == 403
    with pytest.raises(WebSocketDisconnect) as error, client.websocket_connect("/api/v1/kiosk/events"):
        pytest.fail("Le kiosque distant aurait dû être refusé")
    assert error.value.code == 1008


def test_kiosk_validates_host_origin_and_advance_header(kiosk_client):
    client = kiosk_client
    assert client.get("/api/v1/kiosk/state").status_code == 200
    assert client.get("/api/v1/kiosk/state", headers={"Host": "example.test"}).status_code == 403
    assert client.get("/api/v1/kiosk/state", headers={"Origin": "http://example.test"}).status_code == 403
    invalid = client.post("/api/v1/kiosk/advance", json={"playback_id": "0:1"},
                          headers={"X-PiCarousel-Kiosk": "false"})
    assert invalid.status_code == 403
    missing = client.post("/api/v1/kiosk/advance", json={"playback_id": "0:1"})
    assert missing.status_code == 422
    with pytest.raises(WebSocketDisconnect), client.websocket_connect(
        "ws://127.0.0.1:8000/api/v1/kiosk/events", headers={"Origin": "http://example.test"}
    ):
        pytest.fail("La connexion WebSocket interorigine aurait dû être refusée")


def test_websocket_notifies_after_media_playlist_and_player_commit(client):
    with client.websocket_connect("/api/v1/events") as socket:
        assert socket.receive_json() == {"type": "ready"}
        media = client.post("/api/v1/media", files={"files": ("image.png", image_bytes())})
        assert media.status_code == 201
        media_id = media.json()[0]["id"]
        assert socket.receive_json() == {"type": "changed"}
        assert client.get("/api/v1/media").json()[0]["id"] == media_id
        response = client.post("/api/v1/playlists", json={
            "name": "Nouveau", "items": [{"media_id": media_id}],
        })
        assert response.status_code == 201
        assert socket.receive_json() == {"type": "changed"}
        playlist_id = response.json()["id"]
        assert client.post(f"/api/v1/playlists/{playlist_id}/activate").status_code == 200
        assert socket.receive_json() == {"type": "changed"}
        assert client.get("/api/v1/player/state").json()["media"]["id"] == media_id


def test_kiosk_websocket_accepts_same_origin_and_signals_changes(kiosk_client):
    with kiosk_client.websocket_connect("ws://127.0.0.1:8000/api/v1/kiosk/events",
                                        headers={"Origin": "http://127.0.0.1:8000"}) as socket:
        assert socket.receive_json() == {"type": "ready"}
        assert kiosk_client.post("/api/v1/player/commands/pause").status_code == 200
        assert socket.receive_json() == {"type": "changed"}
