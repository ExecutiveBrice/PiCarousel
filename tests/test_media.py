from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def test_playlist_orders_media_and_exposes_relative_urls(client: TestClient, catalog_contents):
    response = client.get("/api/v1/playlist")
    assert response.status_code == 200
    assert response.json() == {"items": [
        {"id": 1, "name": "Bienvenue", "kind": "image", "url": "/api/v1/media/1",
         "wifi_qr": False, "fit": "contain", "display_format": "a4-portrait"},
        {"id": 2, "name": "Affiche", "kind": "image", "url": "/api/v1/media/2",
         "wifi_qr": False, "fit": "contain", "display_format": "a4-portrait"},
        {"id": 3, "name": "Vidéo", "kind": "video", "url": "/api/v1/media/3",
         "wifi_qr": False, "fit": "contain", "display_format": "a4-portrait"},
    ]}


def test_image_returns_content_and_type(client: TestClient, catalog_contents):
    response = client.get("/api/v1/media/1")
    assert response.status_code == 200
    assert response.headers["content-type"] == "image/jpeg"
    assert response.headers["x-content-type-options"] == "nosniff"
    assert response.content == catalog_contents[1]


def test_video_accepts_range_request(client: TestClient, catalog_contents):
    response = client.get("/api/v1/media/3", headers={"Range": "bytes=2-5"})
    assert response.status_code == 206
    assert response.headers["content-type"] == "video/mp4"
    assert response.headers["content-range"] == "bytes 2-5/10"
    assert response.content == catalog_contents[3][2:6]


def test_range_outside_media_returns_416(client: TestClient, catalog_contents):
    response = client.get("/api/v1/media/3", headers={"Range": "bytes=20-30"})
    assert response.status_code == 416


@pytest.mark.parametrize("media_id", [2, 99])
def test_unknown_or_missing_media_returns_404(client: TestClient, catalog_contents, media_id: int):
    assert client.get(f"/api/v1/media/{media_id}").status_code == 404


@pytest.mark.parametrize("media_id", ["invalid", "0", "-1", str(2**63)])
def test_invalid_media_id_returns_422(client: TestClient, media_id: str):
    assert client.get(f"/api/v1/media/{media_id}").status_code == 422


def test_media_refuses_symlink(client: TestClient, catalog_contents, data_dir: Path):
    other_file = data_dir / "private.png"
    other_file.write_bytes(b"outside the media directory")
    (data_dir / "media" / "2.png").symlink_to(other_file)
    assert client.get("/api/v1/media/2").status_code == 404
