import sqlite3
import subprocess
from collections.abc import Iterator
from contextlib import closing
from io import BytesIO
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from picarousel.app import create_app
from picarousel.config import Settings


TEST_KEY = "cle-locale-pour-les-tests"


def image_bytes(format: str = "PNG", color: str = "red") -> bytes:
    buffer = BytesIO()
    Image.new("RGB", (32, 24), color).save(buffer, format=format)
    return buffer.getvalue()


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    return tmp_path / "Données #1"


@pytest.fixture
def client(data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app(Settings(data_dir=data_dir, api_key=TEST_KEY))) as test_client:
        yield test_client


@pytest.fixture
def auth() -> dict[str, str]:
    return {"X-API-Key": TEST_KEY}


@pytest.fixture
def kiosk_client(data_dir: Path) -> Iterator[TestClient]:
    with TestClient(create_app(Settings(data_dir=data_dir, api_key=TEST_KEY)),
                    base_url="http://127.0.0.1:8000", client=("127.0.0.1", 40001)) as test_client:
        yield test_client


@pytest.fixture(scope="session")
def mp4_bytes(tmp_path_factory) -> bytes:
    path = tmp_path_factory.mktemp("mp4") / "fixture.mp4"
    subprocess.run([
        "ffmpeg", "-nostdin", "-v", "error", "-f", "lavfi", "-i", "testsrc2=size=64x48:rate=12",
        "-t", "0.5", "-c:v", "libx264", "-threads", "1", "-pix_fmt", "yuv420p", str(path),
    ], check=True, timeout=15)
    return path.read_bytes()


@pytest.fixture
def catalog_contents(client: TestClient, data_dir: Path) -> dict[int, bytes]:
    with closing(sqlite3.connect(data_dir / "catalog.sqlite3")) as connection, connection:
        connection.executemany(
            "INSERT INTO media (id, name, format) VALUES (?, ?, ?)",
            [(3, "Vidéo", "mp4"), (1, "Bienvenue", "jpg"), (2, "Affiche", "png")],
        )
        connection.executemany(
            "INSERT INTO playlist_items (playlist_id, media_id, position, enabled) VALUES (1, ?, ?, 1)",
            [(3, 2), (1, 0), (2, 1)],
        )
    image = b"fixture image"
    video = b"0123456789"
    (data_dir / "media" / "1.jpg").write_bytes(image)
    (data_dir / "media" / "3.mp4").write_bytes(video)
    return {1: image, 3: video}
