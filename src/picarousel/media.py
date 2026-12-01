import errno
import hashlib
import json
import logging
import os
import shutil
import sqlite3
import struct
import subprocess
from collections.abc import Callable
from dataclasses import dataclass
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import BinaryIO

from PIL import Image, ImageDraw, ImageFont, ImageOps

from picarousel.catalog import Catalog
from picarousel.config import HOTSPOT_ADDRESS, HOTSPOT_HOSTNAME, Settings
from picarousel.errors import DomainError
from picarousel.playback import Playback


logger = logging.getLogger(__name__)
IMAGE_FORMATS = {"JPEG": "jpg", "PNG": "png", "WEBP": "webp", "GIF": "gif"}
THUMBNAIL_SIZE = 320
MAX_PIXELS = 24_000_000
CHUNK_SIZE = 1024 * 1024
MP4_BRANDS = {b"isom", b"mp41", b"mp42", b"avc1", b"M4V ", b"dash", b"MSNV"}
MP4_INPUT = [
    "-protocol_whitelist", "file", "-f", "mov", "-enable_drefs", "0", "-use_absolute_path", "0",
]


@dataclass(frozen=True)
class Upload:
    filename: str
    file: BinaryIO
    size: int | None


@dataclass(frozen=True)
class PreparedMedia:
    name: str
    format: str
    sha256: str
    size: int
    codec: str | None
    content: Path
    thumbnail: Path


def _sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _looks_like_mp4(path: Path) -> bool:
    # Le démultiplexeur MOV gère aussi QuickTime et d'autres conteneurs ISO BMFF.
    # Exiger une marque MP4 avant de lui transmettre le fichier.
    with path.open("rb") as source:
        header = source.read(8)
        if len(header) != 8:
            return False
        size, box = struct.unpack(">I4s", header)
        if box != b"ftyp" or not 16 <= size <= 4096 or size % 4:
            return False
        payload = source.read(size - 8)
    if len(payload) != size - 8 or payload[:4] == b"qt  ":
        return False
    brands = [payload[:4], *(payload[i:i + 4] for i in range(8, len(payload), 4))]
    return any(brand in MP4_BRANDS or brand[:3] == b"iso" for brand in brands)


def _run_video_tool(command: list[str]) -> bytes:
    try:
        return subprocess.run(command, capture_output=True, check=True, timeout=30).stdout
    except FileNotFoundError as error:
        raise DomainError(503, f"Outil local {command[0]} indisponible.") from error
    except (subprocess.CalledProcessError, subprocess.TimeoutExpired) as error:
        raise DomainError(415, "Vidéo MP4 illisible ou trop complexe pour l’import.") from error


def _video_thumbnail(source: Path, target: Path) -> str:
    report = _run_video_tool([
        "ffprobe", "-v", "error", "-max_alloc", "67108864", *MP4_INPUT,
        "-select_streams", "V:0", "-show_entries", "stream=index,codec_name,width,height",
        "-of", "json", str(source),
    ])
    streams = json.loads(report).get("streams", [])
    if not streams:
        raise DomainError(415, "Le fichier MP4 doit contenir une piste vidéo.")
    stream = streams[0]
    width, height = stream.get("width", 0), stream.get("height", 0)
    if not (width > 0 and height > 0 and width * height <= MAX_PIXELS and stream.get("codec_name")):
        raise DomainError(415, "Piste vidéo illisible ou résolution excessive.")
    _run_video_tool([
        "ffmpeg", "-nostdin", "-v", "error", "-xerror", "-max_alloc", "67108864", "-threads", "1",
        "-filter_threads", "1", *MP4_INPUT, "-i", str(source), "-map", f"0:{stream['index']}",
        "-frames:v", "1", "-vf",
        f"scale={THUMBNAIL_SIZE}:{THUMBNAIL_SIZE}:force_original_aspect_ratio=decrease",
        "-pix_fmt", "yuvj420p", "-c:v", "mjpeg", "-threads", "1", "-f", "image2", "-update", "1",
        str(target),
    ])
    if not target.is_file() or target.stat().st_size == 0:
        raise DomainError(415, "Aucune image décodable dans la vidéo.")
    return stream["codec_name"]


def _image_thumbnail(source: Path, target: Path) -> str:
    try:
        with Image.open(source, formats=list(IMAGE_FORMATS)) as image:
            if image.width * image.height > MAX_PIXELS:
                raise DomainError(415, "Résolution d’image excessive.")
            image_format = IMAGE_FORMATS[image.format]
            image.verify()
        with Image.open(source, formats=list(IMAGE_FORMATS)) as image:
            image.load()
            thumbnail = ImageOps.exif_transpose(image)
            thumbnail.thumbnail((THUMBNAIL_SIZE, THUMBNAIL_SIZE))
            thumbnail.convert("RGB").save(target, "JPEG", quality=82)
    except (Image.DecompressionBombError, Image.DecompressionBombWarning, SyntaxError,
            ValueError, OSError) as error:
        if isinstance(error, OSError) and error.errno is not None:
            raise
        raise DomainError(415, "Contenu JPEG, PNG, WebP, GIF ou MP4 valide attendu.") from error
    return image_format


def _wifi_qr_card(png: bytes) -> bytes:
    with Image.open(BytesIO(png), formats=["PNG"]) as image:
        qr = image.convert("RGB").resize((image.width * 2, image.height * 2), Image.Resampling.NEAREST)
    width = max(qr.width + 48, 620)
    card = Image.new("RGB", (width, qr.height + 154), "white")
    card.paste(qr, ((width - qr.width) // 2, 20))
    draw = ImageDraw.Draw(card)
    for label, top, size in (
        (f"http://{HOTSPOT_ADDRESS}", qr.height + 34, 42),
        (f"http://{HOTSPOT_HOSTNAME}", qr.height + 94, 30),
    ):
        try:
            font = ImageFont.truetype("DejaVuSans-Bold.ttf", size)
        except OSError:
            font = ImageFont.load_default(size=size)
        draw.text((width // 2, top), label, fill="black", font=font, anchor="mt")
    output = BytesIO()
    card.save(output, "PNG")
    return output.getvalue()


class MediaLibrary:
    def __init__(self, catalog: Catalog, settings: Settings) -> None:
        self.catalog = catalog
        self.settings = settings

    def disk_usage(self) -> dict[str, int]:
        usage = shutil.disk_usage(self.catalog.data_dir)
        return dict(total_bytes=usage.total, used_bytes=usage.used, free_bytes=usage.free)

    def check_capacity(self, bytes_needed: int = 0) -> None:
        if self.catalog.readonly():
            raise DomainError(503, "Le stockage est en lecture seule. La diffusion reste disponible.")
        if self.disk_usage()["free_bytes"] - bytes_needed < self.settings.disk_reserve_bytes:
            raise DomainError(507, "Espace disque insuffisant pour importer en préservant la réserve.")

    def import_files(self, uploads: list[Upload]) -> list[sqlite3.Row]:
        if any(upload.size is not None and upload.size > self.settings.max_file_bytes for upload in uploads):
            raise DomainError(413, "Un fichier dépasse la limite individuelle.")
        known_total = sum(upload.size or 0 for upload in uploads)
        if known_total > self.settings.max_batch_bytes:
            raise DomainError(413, "Le lot de fichiers dépasse la limite cumulée.")
        self.check_capacity(known_total)

        try:
            with TemporaryDirectory(prefix="import-", dir=self.catalog.staging_dir) as directory:
                directory = Path(directory)
                files = []
                remaining = self.settings.max_batch_bytes
                for index, upload in enumerate(uploads):
                    prepared = self._prepare(upload, directory, index, remaining)
                    files.append(prepared)
                    remaining -= prepared.size
                return self._publish(files)
        except OSError as error:
            if error.errno in (errno.ENOSPC, errno.EDQUOT):
                raise DomainError(507, "Espace disque insuffisant.") from error
            raise

    def sync_wifi_qr(self, payload: str, encode: Callable[[str], bytes], playback: Playback) -> bool:
        credentials_digest = hashlib.sha256(payload.encode()).hexdigest()
        digest = f"{credentials_digest}:{HOTSPOT_ADDRESS}:{HOTSPOT_HOSTNAME}"
        with self.catalog.read() as connection:
            previous = connection.execute("""
                SELECT digest, EXISTS (SELECT 1 FROM media WHERE wifi_qr = 1) AS has_image
                FROM wifi_enrollment WHERE id = 1
            """).fetchone()
        refresh_layout = previous is not None and previous["digest"].partition(":")[0] == credentials_digest
        if refresh_layout and (previous["digest"] == digest or not previous["has_image"]):
            return False
        image = _wifi_qr_card(encode(payload))
        self.check_capacity(len(image))
        with TemporaryDirectory(prefix="import-", dir=self.catalog.staging_dir) as directory:
            qr = self._prepare(Upload("Connexion Wi-Fi.png", BytesIO(image), len(image)),
                               Path(directory), 0, self.settings.max_batch_bytes)
            with playback.lock:
                return bool(self._publish([qr], (digest, playback), refresh_layout=refresh_layout))

    def _prepare(self, upload: Upload, directory: Path, index: int, remaining: int) -> PreparedMedia:
        source, thumbnail = directory / f"{index}.part", directory / f"{index}.jpg"
        digest = hashlib.sha256()
        size = 0
        with source.open("xb") as target:
            while chunk := upload.file.read(CHUNK_SIZE):
                size += len(chunk)
                if size > self.settings.max_file_bytes or size > remaining:
                    raise DomainError(413, "Limite de taille d’import dépassée.")
                self.check_capacity(len(chunk))
                digest.update(chunk)
                target.write(chunk)
            target.flush()
            os.fsync(target.fileno())
        if size == 0:
            raise DomainError(415, "Fichier vide.")

        codec = None
        if _looks_like_mp4(source):
            file_format = "mp4"
            codec = _video_thumbnail(source, thumbnail)
        else:
            file_format = _image_thumbnail(source, thumbnail)
        source.chmod(0o644)
        with thumbnail.open("rb") as target:
            os.fsync(target.fileno())

        name = upload.filename.replace("\\", "/").rsplit("/", 1)[-1].strip()[:255]
        return PreparedMedia(name or f"media.{file_format}", file_format, digest.hexdigest(),
                             size, codec, source, thumbnail)

    def _publish(self, files: list[PreparedMedia], wifi: tuple[str, Playback] | None = None, *,
                 refresh_layout: bool = False) -> list[sqlite3.Row]:
        rows = []
        moved: list[Path] = []
        ready_to_commit = False
        previous = None
        try:
            with self.catalog.write() as connection:
                if wifi is not None and connection.execute(
                    "SELECT 1 FROM wifi_enrollment WHERE id = 1 AND digest = ?", (wifi[0],),
                ).fetchone():
                    return []
                if wifi is not None:
                    previous = connection.execute("SELECT id, format FROM media WHERE wifi_qr = 1").fetchone()
                    if previous is None and refresh_layout:
                        return []
                for file in files:
                    if wifi is None:
                        duplicate = connection.execute(
                            "SELECT id FROM media WHERE sha256 = ?", (file.sha256,)
                        ).fetchone()
                        if duplicate:
                            raise DomainError(409, f"Média déjà présent (identifiant {duplicate['id']}).")
                    rows.append(connection.execute(
                        """INSERT INTO media (name, format, sha256, size_bytes, codec, wifi_qr)
                           VALUES (?, ?, ?, ?, ?, ?) RETURNING *""",
                        (file.name, file.format, file.sha256, file.size, file.codec, int(wifi is not None)),
                    ).fetchone())

                if wifi is not None:
                    digest, playback = wifi
                    media_id = rows[0]["id"]
                    playback.replace_wifi_qr(connection, previous["id"] if previous else None, media_id,
                                             add_to_active=not refresh_layout)
                    if previous is not None:
                        connection.execute("DELETE FROM media WHERE id = ?", (previous["id"],))
                    connection.execute("""
                        INSERT INTO wifi_enrollment (id, digest) VALUES (1, ?)
                        ON CONFLICT(id) DO UPDATE SET digest = excluded.digest
                    """, (digest,))

                for file, row in zip(files, rows, strict=True):
                    for source, target in (
                        (file.content, self.catalog.media_path(row["id"], file.format)),
                        (file.thumbnail, self.catalog.thumbnail_path(row["id"])),
                    ):
                        os.replace(source, target)
                        moved.append(target)
                _sync_directory(self.catalog.media_dir)
                _sync_directory(self.catalog.thumbnail_dir)
                ready_to_commit = True
        except BaseException:
            if not ready_to_commit:
                self._remove_files(moved)
            raise
        if previous is not None:
            self._remove_files([
                self.catalog.media_path(previous["id"], previous["format"]), self.catalog.thumbnail_path(previous["id"]),
            ])
        return rows

    def delete(self, media_id: int | None = None) -> list[int]:
        with self.catalog.write() as connection:
            condition = """
                NOT EXISTS (SELECT 1 FROM playlist_items WHERE media_id = media.id)
                AND NOT EXISTS (SELECT 1 FROM player WHERE priority_id = media.id)
                AND NOT EXISTS (SELECT 1 FROM player WHERE cursor = media.id)
            """
            if media_id is None:
                rows = connection.execute(f"DELETE FROM media WHERE {condition} RETURNING id, format").fetchall()
            else:
                rows = connection.execute(
                    f"DELETE FROM media WHERE id = ? AND {condition} RETURNING id, format", (media_id,)
                ).fetchall()
                if not rows:
                    exists = connection.execute("SELECT id FROM media WHERE id = ?", (media_id,)).fetchone()
                    if exists:
                        raise DomainError(409, "Le média est utilisé par une playlist ou le lecteur.")
                    raise DomainError(404, "Média introuvable.")

        for row in rows:
            self._remove_files([
                self.catalog.media_path(row["id"], row["format"]), self.catalog.thumbnail_path(row["id"])
            ])
        return sorted(row["id"] for row in rows)

    @staticmethod
    def _remove_files(paths: list[Path]) -> None:
        for path in paths:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                logger.warning("Nettoyage différé du fichier %s.", path.name, exc_info=True)
