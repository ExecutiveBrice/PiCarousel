import pytest
from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect

from conftest import image_bytes
from picarousel.app import create_app
from picarousel.config import Settings


@pytest.mark.parametrize(("method", "path"), [
    ("GET", "/media"), ("GET", "/media/disk"), ("POST", "/media"),
    ("DELETE", "/media/1"), ("DELETE", "/media/unused"),
    ("GET", "/playlists"), ("POST", "/playlists"), ("GET", "/playlists/1"),
    ("PUT", "/playlists/1"), ("DELETE", "/playlists/1"), ("POST", "/playlists/1/activate"),
    ("GET", "/player/state"), ("POST", "/player/commands/pause"), ("POST", "/player/priority"),
])
def test_operations_require_api_key(client, method, path):
    response = client.request(method, f"/api/v1{path}", json={} if method in ("POST", "PUT") else None)
    assert response.status_code == 401, response.text
    response = client.request(method, f"/api/v1{path}", headers={"X-API-Key": "wrong"})
    assert response.status_code == 401, response.text


def test_unconfigured_key_only_disables_administration(tmp_path):
    with TestClient(create_app(Settings(data_dir=tmp_path))) as client:
        assert client.get("/api/v1/media").status_code == 503
        assert client.get("/api/v1/playlist").status_code == 200
        assert client.get("/api/v1/health").status_code == 200


def test_key_in_query_is_ignored(client):
    assert client.get("/api/v1/media?api_key=cle-locale-pour-les-tests").status_code == 401


def test_admin_rejects_cross_origin_mutations_and_does_not_enable_cors(client, auth):
    endpoint = "/api/v1/player/commands/pause"
    origin = {"Origin": "https://other.invalid"}
    assert client.post(endpoint, headers={**auth, **origin}).status_code == 403
    preflight = client.options(endpoint, headers={**origin, "Access-Control-Request-Method": "POST",
                                                  "Access-Control-Request-Headers": "X-API-Key"})
    assert "access-control-allow-origin" not in preflight.headers
    assert client.post(endpoint, headers={**auth, "Origin": "http://testserver"}).status_code == 200


def test_revoking_key_closes_its_open_websocket_without_closing_owner(client, auth):
    result = client.post("/api/v1/settings/api-keys", headers=auth, json={"name": "Intégration"})
    assert result.headers["cache-control"] == "no-store"
    key = result.json()
    endpoint = f"/api/v1/settings/api-keys/{key['id']}"
    with client.websocket_connect("/api/v1/events", headers=auth.copy()) as owner, client.websocket_connect(
        "/api/v1/events", headers={"X-API-Key": key["key"]}
    ) as integration:
        assert integration.receive_json() == {"type": "ready"}
        assert owner.receive_json() == {"type": "ready"}
        assert client.delete(endpoint, headers=auth).status_code == 204
        with pytest.raises(WebSocketDisconnect) as error:
            integration.receive_json()
        assert error.value.code == 1008
        assert client.post("/api/v1/player/commands/pause", headers=auth).status_code == 200
        assert owner.receive_json() == {"type": "changed"}


def test_kiosk_rejects_remote_even_with_api_key(client, auth):
    assert client.get("http://127.0.0.1/api/v1/kiosk/state", headers=auth).status_code == 403
    with pytest.raises(WebSocketDisconnect) as error, client.websocket_connect("/api/v1/kiosk/events", headers=auth):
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


def test_websocket_requires_api_key(client):
    for headers in ({}, {"X-API-Key": "wrong"}):
        with pytest.raises(WebSocketDisconnect) as error, client.websocket_connect("/api/v1/events", headers=headers):
            pytest.fail("La connexion WebSocket aurait dû être refusée")
        assert error.value.code == 1008


def test_websocket_notifies_after_media_playlist_and_player_commit(client, auth):
    with client.websocket_connect("/api/v1/events", headers=auth.copy()) as socket:
        assert socket.receive_json() == {"type": "ready"}
        media = client.post("/api/v1/media", headers=auth, files={"files": ("image.png", image_bytes())})
        assert media.status_code == 201
        media_id = media.json()[0]["id"]
        assert socket.receive_json() == {"type": "changed"}
        assert client.get("/api/v1/media", headers=auth).json()[0]["id"] == media_id
        response = client.post("/api/v1/playlists", headers=auth, json={
            "name": "Nouveau", "items": [{"media_id": media_id}],
        })
        assert response.status_code == 201
        assert socket.receive_json() == {"type": "changed"}
        playlist_id = response.json()["id"]
        assert client.post(f"/api/v1/playlists/{playlist_id}/activate", headers=auth).status_code == 200
        assert socket.receive_json() == {"type": "changed"}
        assert client.get("/api/v1/player/state", headers=auth).json()["media"]["id"] == media_id


def test_kiosk_websocket_accepts_same_origin_and_signals_changes(kiosk_client, auth):
    with kiosk_client.websocket_connect("ws://127.0.0.1:8000/api/v1/kiosk/events",
                                        headers={"Origin": "http://127.0.0.1:8000"}) as socket:
        assert socket.receive_json() == {"type": "ready"}
        assert kiosk_client.post("/api/v1/player/commands/pause", headers=auth).status_code == 200
        assert socket.receive_json() == {"type": "changed"}
