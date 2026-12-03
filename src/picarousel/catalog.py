import errno
import hashlib
import logging
import os
import re
import shutil
import sqlite3
import tempfile
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path


if os.name == "nt":
    import msvcrt
else:
    import fcntl


MEDIA_TYPES = {
    "jpg": "image/jpeg",
    "png": "image/png",
    "webp": "image/webp",
    "gif": "image/gif",
    "mp4": "video/mp4",
    "webm": "video/webm",
}
SCHEMA_VERSION = 7
logger = logging.getLogger(__name__)

PLAYLIST_SCHEMA = """
CREATE TABLE playlists (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL COLLATE NOCASE UNIQUE,
    mode TEXT NOT NULL CHECK (mode IN ('sequential', 'shuffle')),
    transition TEXT NOT NULL CHECK (transition IN ('cut', 'fade', 'slide')),
    fit TEXT NOT NULL DEFAULT 'contain' CHECK (fit IN ('contain', 'cover', 'stretch')),
    background TEXT NOT NULL DEFAULT '#000000',
    audio INTEGER NOT NULL DEFAULT 0 CHECK (audio IN (0, 1))
)
"""


SCHEMA = (
    """
    CREATE TABLE media (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL CHECK (length(trim(name)) > 0),
        format TEXT NOT NULL CHECK (format IN ('jpg', 'png', 'webp', 'gif', 'mp4', 'webm')),
        sha256 TEXT,
        size_bytes INTEGER,
        codec TEXT
    )
    """,
    "CREATE INDEX media_sha256 ON media(sha256)",
    PLAYLIST_SCHEMA,
    """
    CREATE TABLE playlist_items (
        playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE CASCADE,
        media_id INTEGER NOT NULL REFERENCES media(id) ON DELETE RESTRICT,
        position INTEGER NOT NULL,
        duration_seconds REAL,
        enabled INTEGER NOT NULL CHECK (enabled IN (0, 1)),
        starts_at TEXT,
        ends_at TEXT,
        PRIMARY KEY (playlist_id, media_id),
        UNIQUE (playlist_id, position)
    )
    """,
    "CREATE INDEX playlist_items_media ON playlist_items(media_id)",
    """
    CREATE TABLE player (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        playlist_id INTEGER NOT NULL REFERENCES playlists(id) ON DELETE RESTRICT,
        cursor INTEGER REFERENCES media(id) ON DELETE SET NULL,
        status TEXT NOT NULL CHECK (status IN ('playing', 'paused')),
        seed INTEGER NOT NULL,
        revision INTEGER NOT NULL DEFAULT 0,
        command_revision INTEGER NOT NULL DEFAULT 0,
        priority_id INTEGER REFERENCES media(id) ON DELETE RESTRICT,
        priority_duration REAL,
        resume_status TEXT CHECK (resume_status IN ('playing', 'paused'))
    )
    """,
    "INSERT INTO playlists (id, name, mode, transition) VALUES (1, 'Par défaut', 'sequential', 'cut')",
    "INSERT INTO player (id, playlist_id, status, seed) VALUES (1, 1, 'playing', 0)",
)


ADMIN_SCHEMA = (
    """CREATE TABLE display_settings (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        orientation TEXT NOT NULL DEFAULT 'auto',
        duration_seconds REAL NOT NULL DEFAULT 8,
        transition TEXT NOT NULL DEFAULT 'cut',
        fit TEXT NOT NULL DEFAULT 'contain'
    )""",
    "INSERT INTO display_settings (id) VALUES (1)",
    """CREATE TABLE api_keys (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        name TEXT NOT NULL,
        digest TEXT NOT NULL UNIQUE,
        created_at TEXT NOT NULL
    )""",
    "ALTER TABLE player ADD COLUMN volume INTEGER NOT NULL DEFAULT 100",
    "ALTER TABLE player ADD COLUMN blackout_until TEXT",
)


class Catalog:
    def __init__(self, data_dir: Path) -> None:
        self.data_dir = data_dir.expanduser().resolve()
        self.database_path = self.data_dir / "catalog.sqlite3"
        self.media_dir = self.data_dir / "media"
        self.thumbnail_dir = self.data_dir / "thumbnails"
        self.staging_dir = self.data_dir / ".staging"

    @contextmanager
    def exclusive(self, runtime: Path | None = None) -> Iterator[None]:
        directory = runtime or self.data_dir
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / ".picarousel.lock"
        # Sur le Pi, un verrou existant reste utilisable sur un volume en lecture seule.
        mode = "rb" if os.name != "nt" and path.exists() else "a+b"
        with path.open(mode) as lock:
            try:
                if os.name == "nt":
                    lock.seek(0)
                    msvcrt.locking(lock.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as error:
                busy = errno.EACCES if os.name == "nt" else errno.EAGAIN
                if error.errno != busy:
                    raise
                raise RuntimeError("Le répertoire de données est déjà utilisé par PiCarousel.") from error
            yield

    def initialize(self) -> None:
        if self.data_dir.is_dir() and not self.readonly():
            self._clear_staging()
        if self.database_path.is_file():
            # L’ouverture RW permet à SQLite de récupérer un journal chaud.
            mode = "ro" if self.readonly() else "rw"
            with closing(sqlite3.connect(f"{self.database_path.as_uri()}?mode={mode}", uri=True)) as connection:
                version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version == SCHEMA_VERSION:
                self.check_ready()
                if not self.readonly():
                    self.prepare_directories()
                    self._recover_files()
                return
        elif ((self.data_dir / "kiosk-fallback.json").exists()
              or any(directory.is_dir() and any(directory.iterdir())
                     for directory in (self.media_dir, self.thumbnail_dir))):
            raise sqlite3.DatabaseError("Catalogue absent alors que des données de diffusion existent.")
        self.prepare_directories()
        with closing(sqlite3.connect(self.database_path)) as connection, connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = OFF")
            connection.execute("PRAGMA synchronous = FULL")
            connection.execute("BEGIN IMMEDIATE")
            version = connection.execute("PRAGMA user_version").fetchone()[0]
            if version in (0, 1):
                if version == 1:
                    connection.execute("ALTER TABLE media RENAME TO media_v1")
                for statement in SCHEMA:
                    connection.execute(statement)
                if version == 1:
                    self._migrate_media(connection)
            elif version == 2:
                self._migrate_presentation(connection)
            elif version not in (3, 4, 5, 6, SCHEMA_VERSION):
                raise RuntimeError(f"Version du catalogue SQLite non prise en charge ({version}).")
            if version < 4:
                for statement in ADMIN_SCHEMA:
                    connection.execute(statement)
            if version < 5:
                connection.execute("ALTER TABLE playlists ADD COLUMN edit_revision INTEGER NOT NULL DEFAULT 0")
            if version < 6:
                connection.execute("ALTER TABLE media ADD COLUMN wifi_qr INTEGER NOT NULL DEFAULT 0 CHECK (wifi_qr IN (0, 1))")
                connection.execute("CREATE TABLE wifi_enrollment (id INTEGER PRIMARY KEY CHECK (id = 1), digest TEXT NOT NULL)")
            if version < 7:
                connection.execute("""
                    ALTER TABLE playlist_items ADD COLUMN fit TEXT NOT NULL DEFAULT 'contain'
                    CHECK (fit IN ('contain', 'cover', 'stretch'))
                """)
                connection.execute("""
                    ALTER TABLE playlist_items ADD COLUMN display_format TEXT NOT NULL DEFAULT 'a4-portrait'
                    CHECK (display_format IN ('a4-portrait', 'a4-landscape', '16:9', '4:5', '1:1', '9:16', '4:3'))
                """)
                connection.execute("""
                    UPDATE playlist_items SET fit = (
                        SELECT fit FROM playlists WHERE id = playlist_items.playlist_id
                    )
                """)
            if version < SCHEMA_VERSION:
                if connection.execute("PRAGMA foreign_key_check").fetchone():
                    raise RuntimeError("Références invalides dans le catalogue migré.")
                connection.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
        self.check_ready()
        self._recover_files()

    def prepare_directories(self) -> None:
        for directory in (self.media_dir, self.thumbnail_dir, self.staging_dir):
            directory.mkdir(parents=True, exist_ok=True)

    def readonly(self) -> bool:
        if os.name == "nt":
            return False
        return bool(os.statvfs(self.data_dir).f_flag & os.ST_RDONLY)

    @staticmethod
    def _migrate_presentation(connection: sqlite3.Connection) -> None:
        sequence = connection.execute("SELECT seq FROM sqlite_sequence WHERE name = 'playlists'").fetchone()
        connection.execute(PLAYLIST_SCHEMA.replace("CREATE TABLE playlists", "CREATE TABLE playlists_v3"))
        connection.execute("""
            INSERT INTO playlists_v3 (id, name, mode, transition)
            SELECT id, name, mode, transition FROM playlists
        """)
        connection.execute("DROP TABLE playlists")
        connection.execute("ALTER TABLE playlists_v3 RENAME TO playlists")
        if sequence is not None:
            connection.execute("UPDATE sqlite_sequence SET seq = ? WHERE name = 'playlists'", (sequence["seq"],))
        connection.execute("ALTER TABLE player ADD COLUMN command_revision INTEGER NOT NULL DEFAULT 0")

    def _migrate_media(self, connection: sqlite3.Connection) -> None:
        for position, row in enumerate(connection.execute(
            "SELECT id, name, format FROM media_v1 ORDER BY position, id"
        )):
            path = self.media_path(row["id"], row["format"])
            digest = size = None
            if self.is_regular_file(path):
                with path.open("rb") as source:
                    size = path.stat().st_size
                    digest = hashlib.file_digest(source, "sha256").hexdigest()
            connection.execute(
                "INSERT INTO media (id, name, format, sha256, size_bytes) VALUES (?, ?, ?, ?, ?)",
                (row["id"], row["name"], row["format"], digest, size),
            )
            connection.execute(
                "INSERT INTO playlist_items (playlist_id, media_id, position, enabled) VALUES (1, ?, ?, 1)",
                (row["id"], position),
            )
        connection.execute("DROP TABLE media_v1")

    def _clear_staging(self) -> None:
        for path in self.data_dir.glob(".picarousel-*"):
            if path.is_file() and not path.is_symlink():
                path.unlink()
        for path in self.staging_dir.glob("import-*"):
            if path.is_dir() and not path.is_symlink():
                shutil.rmtree(path)
            else:
                path.unlink()

    def _recover_files(self) -> None:
        with self.read() as connection:
            media = {row["id"]: row["format"] for row in connection.execute("SELECT id, format FROM media")}
        recovered = None
        for directory in (self.media_dir, self.thumbnail_dir):
            for path in directory.iterdir():
                match = re.fullmatch(r"([1-9][0-9]{0,18})\.([a-z0-9]+)", path.name)
                if not match:
                    continue
                media_id, extension = int(match[1]), match[2]
                if directory == self.thumbnail_dir:
                    orphaned = extension == "jpg" and media_id not in media
                else:
                    orphaned = extension in MEDIA_TYPES and media.get(media_id) != extension
                if orphaned and path.is_symlink():
                    path.unlink()
                elif orphaned and path.is_file():
                    if recovered is None:
                        archive = self.data_dir / ".recovered"
                        archive.mkdir(mode=0o750, exist_ok=True)
                        recovered = Path(tempfile.mkdtemp(prefix="catalog-", dir=archive))
                    destination = recovered / directory.name
                    destination.mkdir(exist_ok=True)
                    path.rename(destination / path.name)

    @contextmanager
    def read(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(f"{self.database_path.as_uri()}?mode=ro", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            # Les lectures composées partagent un instantané.
            connection.execute("BEGIN")
            yield connection

    @contextmanager
    def write(self) -> Iterator[sqlite3.Connection]:
        with closing(sqlite3.connect(f"{self.database_path.as_uri()}?mode=rw", uri=True)) as connection:
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("PRAGMA synchronous = FULL")
            with connection:
                connection.execute("BEGIN IMMEDIATE")
                yield connection

    def check_ready(self) -> None:
        with self.read() as connection:
            if connection.execute("PRAGMA user_version").fetchone()[0] != SCHEMA_VERSION:
                raise sqlite3.DatabaseError("Migration du catalogue requise.")
            connection.execute("SELECT id, name, format, sha256, wifi_qr FROM media LIMIT 1").fetchone()
            if connection.execute("SELECT playlist_id FROM player WHERE id = 1").fetchone() is None:
                raise sqlite3.DatabaseError("L’état du lecteur est absent.")

    @staticmethod
    def is_regular_file(path: Path) -> bool:
        return not path.is_symlink() and path.is_file()

    def media_path(self, media_id: int, format: str) -> Path:
        return self.media_dir / f"{media_id}.{format}"

    def thumbnail_path(self, media_id: int) -> Path:
        return self.thumbnail_dir / f"{media_id}.jpg"

    def list_media(self, limit: int, offset: int) -> list[sqlite3.Row]:
        with self.read() as connection:
            return connection.execute(
                "SELECT * FROM media ORDER BY id LIMIT ? OFFSET ?", (limit, offset)
            ).fetchall()

    def get_media(self, media_id: int) -> sqlite3.Row | None:
        with self.read() as connection:
            return connection.execute("SELECT * FROM media WHERE id = ?", (media_id,)).fetchone()
