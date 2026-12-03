import random
import secrets
import sqlite3
import time
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from threading import RLock

from picarousel.catalog import MEDIA_TYPES, Catalog
from picarousel.errors import DomainError
from picarousel.models import (
    Command, DisplaySettings, EntryDetails, Fit, MediaItem, OutputInput, PlaybackEntry, PlaybackMedia,
    PlayerState, PlaylistDetails, PlaylistInput, PlaylistMedia, PlaylistSummary, PriorityInput,
)


def media_item(row: sqlite3.Row) -> MediaItem:
    return MediaItem(
        id=row["id"], name=row["name"],
        kind="image" if MEDIA_TYPES[row["format"]].startswith("image/") else "video",
        url=f"/api/v1/media/{row['id']}", wifi_qr=bool(row["wifi_qr"]),
    )


def utc_now() -> datetime:
    return datetime.now(UTC)


def display_duration(item: MediaItem | None, seconds: float | None, default: float) -> float | None:
    return default if seconds is None and item is not None and item.kind == "image" else seconds


def playlist_media(row: sqlite3.Row) -> PlaylistMedia:
    return PlaylistMedia(**media_item(row).model_dump(), fit=row["fit"], display_format=row["display_format"])


def playback_media(row: sqlite3.Row, *, priority_fit: Fit | None = None) -> PlaybackMedia:
    return PlaybackMedia(
        **media_item(row).model_dump(), local_url=f"/api/v1/kiosk/local-media/{row['id']}.{row['format']}",
        fit=priority_fit or row["fit"], display_format="a4-portrait" if priority_fit is not None else row["display_format"],
    )


def playback_entry(row: sqlite3.Row, default: float) -> PlaybackEntry:
    item = playback_media(row)
    return PlaybackEntry(
        **item.model_dump(), duration_seconds=display_duration(item, row["duration_seconds"], default),
        scheduled=row["starts_at"] is not None or row["ends_at"] is not None,
    )


def utc_text(value: datetime | None) -> str | None:
    return value.isoformat(timespec="microseconds") if value is not None else None


@dataclass
class Session:
    row: dict
    entries: list[sqlite3.Row]
    refresh_at: datetime | None
    blackout: bool
    clock_trusted: bool

    def current(self) -> sqlite3.Row | None:
        if not self.entries:
            return None
        return next((entry for entry in self.entries if entry["id"] == self.row["cursor"]), self.entries[0])

    def move(self, offset: int) -> None:
        current = self.current()
        if current is None:
            self.row["cursor"] = None
        else:
            index = self.entries.index(current)
            self.row["cursor"] = self.entries[(index + offset) % len(self.entries)]["id"]

    def clear_priority(self) -> None:
        if self.row["priority_id"] is not None:
            self.row.update(
                priority_id=None, priority_duration=None, status=self.row["resume_status"], resume_status=None
            )

    def save(self, connection: sqlite3.Connection) -> None:
        connection.execute("""
            UPDATE player SET playlist_id = :playlist_id, cursor = :cursor, status = :status,
                seed = :seed, revision = :revision, command_revision = :command_revision, priority_id = :priority_id,
                priority_duration = :priority_duration, resume_status = :resume_status
            WHERE id = 1
        """, self.row)


class Playback:
    def __init__(self, catalog: Catalog, clock: Callable[[], datetime] = utc_now,
                 clock_trusted: Callable[[datetime], bool] = lambda _: True) -> None:
        self.catalog = catalog
        self.clock = clock
        self.clock_trusted = clock_trusted
        self.lock = RLock()
        self.cursor: tuple[int, int, int] | None = None
        self.blackout_deadline: tuple[str, float] | None = None

    def _session(self, connection: sqlite3.Connection, offline: bool = False) -> Session:
        row = dict(connection.execute("""
            SELECT player.*, playlists.mode, playlists.transition, playlists.fit,
                playlists.background, playlists.audio, display_settings.orientation,
                display_settings.duration_seconds AS default_duration
            FROM player JOIN playlists ON playlists.id = player.playlist_id
            CROSS JOIN display_settings WHERE player.id = 1
        """).fetchone())
        row["stored_revision"] = row["revision"]
        if not offline and self.cursor is not None and self.cursor[0] == row["stored_revision"]:
            _, row["cursor"], row["revision"] = self.cursor
        stamp = self.clock()
        trusted = not offline and self.clock_trusted(stamp)
        now = utc_text(stamp)
        entries = connection.execute("""
            SELECT media.*, item.duration_seconds, item.starts_at, item.ends_at, item.fit, item.display_format
            FROM playlist_items item JOIN media ON item.media_id = media.id
            WHERE item.playlist_id = ? AND item.enabled = 1 ORDER BY item.position
        """, (row["playlist_id"],)).fetchall()
        if row["mode"] == "shuffle":
            random.Random(row["seed"]).shuffle(entries)
        eligible = []
        live = self.blackout_deadline
        recent_blackout = live is not None and live[0] == row["blackout_until"] and time.monotonic() < live[1]
        blackout = not offline and bool((not trusted and recent_blackout) or (trusted and row["blackout_until"] and now < row["blackout_until"]))
        next_change = row["blackout_until"] if blackout else None
        for entry in entries:
            start, end = entry["starts_at"], entry["ends_at"]
            if not trusted and (start is not None or end is not None):
                continue
            if (start is None or start <= now) and (end is None or now < end):
                eligible.append(entry)
            for boundary in (start, end):
                if boundary is not None and now < boundary and (next_change is None or boundary < next_change):
                    next_change = boundary
        return Session(row, eligible, datetime.fromisoformat(next_change) if next_change else None, blackout, trusted)

    def public_playlist(self) -> list[PlaylistMedia]:
        with self.lock, self.catalog.read() as connection:
            return [playlist_media(entry) for entry in self._session(connection).entries if not entry["wifi_qr"]]

    def replace_wifi_qr(self, connection: sqlite3.Connection, old_id: int | None, new_id: int, *,
                        add_to_active: bool = True) -> None:
        session = self._session(connection)
        row = session.row
        active_id = row["playlist_id"]
        if old_id is not None:
            current = session.current()
            displayed = row["priority_id"] if row["priority_id"] is not None else (current["id"] if current else None)
            connection.execute("UPDATE playlist_items SET media_id = ? WHERE media_id = ?", (new_id, old_id))
            if old_id in (row["cursor"], row["priority_id"], displayed):
                if row["cursor"] == old_id:
                    row["cursor"] = new_id
                if row["priority_id"] == old_id:
                    row["priority_id"] = new_id
                if displayed == old_id:
                    row["command_revision"] += 1
                row["revision"] += 1
                session.save(connection)
        if add_to_active:
            connection.execute("""
                INSERT INTO playlist_items (playlist_id, media_id, position, enabled)
                SELECT ?, ?, COALESCE(MAX(position) + 1, 0), 1
                FROM playlist_items WHERE playlist_id = ?
                HAVING COUNT(*) < 1000 AND COUNT(*) FILTER (WHERE media_id = ?) = 0
            """, (active_id, new_id, active_id, new_id))
        connection.execute("""
            UPDATE playlists SET edit_revision = edit_revision + 1
            WHERE id IN (SELECT playlist_id FROM playlist_items WHERE media_id = ?)
        """, (new_id,))

    def _snapshot(self, connection: sqlite3.Connection, session: Session) -> PlayerState:
        row = session.row
        current = session.current()
        if row["priority_id"] is None:
            content = current
            duration = content["duration_seconds"] if content is not None else None
            source = "playlist" if content is not None else None
            next_entry = (session.entries[(session.entries.index(current) + 1) % len(session.entries)]
                          if current is not None else None)
        else:
            content = connection.execute("SELECT * FROM media WHERE id = ?", (row["priority_id"],)).fetchone()
            duration = row["priority_duration"]
            source = "priority"
            next_entry = current

        priority_fit = row["fit"] if source == "priority" else None
        media = playback_media(content, priority_fit=priority_fit) if content is not None else None
        return PlayerState(
            playlist_id=row["playlist_id"], status=row["status"] if media is not None else "idle",
            mode=row["mode"], transition=row["transition"], source=source,
            fit=media.fit if media is not None else row["fit"], background=row["background"], audio=row["audio"],
            media=media, duration_seconds=display_duration(media, duration, row["default_duration"]),
            playback_id=f"{row['revision']}:{media.id}" if media is not None else None,
            refresh_at=session.refresh_at, transport=row["status"], command_revision=row["command_revision"],
            next_media=playback_media(next_entry) if next_entry is not None else None,
            queue=[playback_entry(entry, row["default_duration"]) for entry in session.entries],
            orientation=row["orientation"], volume=row["volume"], blackout=session.blackout,
            blackout_until=datetime.fromisoformat(row["blackout_until"]) if session.blackout else None,
            clock_trusted=session.clock_trusted,
        )

    def state(self) -> PlayerState:
        with self.lock, self.catalog.read() as connection:
            return self._snapshot(connection, self._session(connection))

    def fallback_state(self) -> PlayerState:
        with self.lock, self.catalog.read() as connection:
            session = self._session(connection, offline=True)
            session.row.update(cursor=None, priority_id=None, status="playing", revision=0, command_revision=0)
            return self._snapshot(connection, session)

    def set_output(self, output: OutputInput) -> PlayerState:
        with self.lock, self.catalog.write() as connection:
            if output.volume is not None:
                connection.execute("UPDATE player SET volume = ?", (output.volume,))
            if output.blackout_seconds is not None:
                until = self.clock() + timedelta(seconds=output.blackout_seconds) if output.blackout_seconds else None
                deadline = utc_text(until)
                connection.execute("UPDATE player SET blackout_until = ?", (deadline,))
                self.blackout_deadline = (deadline, time.monotonic() + output.blackout_seconds) if deadline else None
            return self._snapshot(connection, self._session(connection))

    def display_settings(self) -> DisplaySettings:
        with self.lock, self.catalog.read() as connection:
            row = connection.execute(
                "SELECT orientation, duration_seconds, transition, fit FROM display_settings WHERE id = 1"
            ).fetchone()
            return DisplaySettings(**dict(row))

    def set_display_settings(self, settings: DisplaySettings) -> DisplaySettings:
        with self.lock, self.catalog.write() as connection:
            values = settings.model_dump()
            if "fit" not in settings.model_fields_set:
                values["fit"] = None
            row = connection.execute("""
                UPDATE display_settings SET orientation = :orientation, duration_seconds = :duration_seconds,
                    transition = :transition, fit = COALESCE(:fit, fit) WHERE id = 1
                RETURNING orientation, duration_seconds, transition, fit
            """, values).fetchone()
        return DisplaySettings(**dict(row))

    def command(self, command: Command) -> PlayerState:
        with self.lock, self.catalog.write() as connection:
            session = self._session(connection)
            row = session.row
            if command == "play":
                session.clear_priority()
                row.update(cursor=None, status="playing", seed=secrets.randbits(63))
            elif command in ("pause", "resume"):
                row["status"] = "paused" if command == "pause" else "playing"
            elif command in ("next", "previous"):
                session.clear_priority()
                session.move(1 if command == "next" else -1)
            elif row["priority_id"] is None:
                raise DomainError(409, "Aucun affichage prioritaire en cours.")
            else:
                session.clear_priority()
            if command not in ("pause", "resume"):
                row["revision"] += 1
                row["command_revision"] += 1
            session.save(connection)
            return self._snapshot(connection, self._session(connection))

    def show(self, show: PriorityInput) -> PlayerState:
        with self.lock, self.catalog.write() as connection:
            media = connection.execute("SELECT id, format FROM media WHERE id = ?", (show.media_id,)).fetchone()
            if media is None or not self.catalog.is_regular_file(self.catalog.media_path(media["id"], media["format"])):
                raise DomainError(404, "Média introuvable.")
            session = self._session(connection)
            row = session.row
            if row["priority_id"] is None:
                current = session.current()
                row["cursor"] = current["id"] if current is not None else None
                row["resume_status"] = row["status"]
            row.update(
                priority_id=show.media_id, priority_duration=show.duration_seconds,
                status="playing", revision=row["revision"] + 1, command_revision=row["command_revision"] + 1,
            )
            session.save(connection)
            return self._snapshot(connection, session)

    def advance(self, playback_id: str) -> PlayerState:
        with self.lock:
            with self.catalog.read() as connection:
                session = self._session(connection)
                row = session.row
                priority = row["priority_id"]
                current = (session.current() if priority is None else connection.execute(
                    "SELECT id FROM media WHERE id = ?", (priority,)
                ).fetchone())
                if current is None or row["status"] != "playing" or playback_id != f"{row['revision']}:{current['id']}":
                    raise DomainError(409, "Cet affichage n’est plus en cours.")
                if priority is None:
                    session.move(1)
                    row["revision"] += 1
                    self.cursor = (row["stored_revision"], row["cursor"], row["revision"])
                    return self._snapshot(connection, session)

            with self.catalog.write() as connection:
                session = self._session(connection)
                session.clear_priority()
                session.row["revision"] += 1
                session.save(connection)
                return self._snapshot(connection, session)

    def _playlist(self, connection: sqlite3.Connection, playlist_id: int) -> PlaylistDetails:
        row = connection.execute("""
            SELECT playlists.*, playlists.id = player.playlist_id AS active
            FROM playlists CROSS JOIN player WHERE playlists.id = ?
        """, (playlist_id,)).fetchone()
        if row is None:
            raise DomainError(404, "Playlist introuvable.")
        items = connection.execute("""
            SELECT media_id, duration_seconds, enabled, starts_at, ends_at, fit, display_format
            FROM playlist_items WHERE playlist_id = ? ORDER BY position
        """, (playlist_id,)).fetchall()
        return PlaylistDetails(**dict(row), items=[EntryDetails.model_validate(dict(item)) for item in items])

    def list_playlists(self) -> list[PlaylistSummary]:
        with self.lock, self.catalog.read() as connection:
            return [PlaylistSummary(**dict(row)) for row in connection.execute("""
                SELECT playlists.*, playlists.id = player.playlist_id AS active
                FROM playlists CROSS JOIN player ORDER BY playlists.id
            """)]

    def get_playlist(self, playlist_id: int) -> PlaylistDetails:
        with self.lock, self.catalog.read() as connection:
            return self._playlist(connection, playlist_id)

    def save_playlist(self, playlist: PlaylistInput, playlist_id: int | None = None) -> PlaylistDetails:
        with self.lock, self.catalog.write() as connection:
            if playlist_id is not None:
                previous = self._playlist(connection, playlist_id)
                if playlist.edit_revision is not None and playlist.edit_revision != previous.edit_revision:
                    raise DomainError(409, "Cette playlist a changé. Rechargez-la avant d’enregistrer.")
            else:
                previous = None
            conflict = connection.execute(
                "SELECT id FROM playlists WHERE name = ? AND id != ?", (playlist.name, playlist_id or 0)
            ).fetchone()
            if conflict:
                raise DomainError(409, "Une playlist porte déjà ce nom.")

            current = self._session(connection).current() if previous is not None and previous.active else None
            values = playlist.model_dump()
            if previous is None:
                defaults = connection.execute("SELECT transition, fit FROM display_settings WHERE id = 1").fetchone()
                for field in ("transition", "fit"):
                    if field not in playlist.model_fields_set:
                        values[field] = defaults[field]
            elif "fit" not in playlist.model_fields_set:
                values["fit"] = previous.fit
            presentation = tuple(values[field] for field in ("name", "mode", "transition", "fit", "background", "audio"))
            if previous is None:
                playlist_id = connection.execute(
                    "INSERT INTO playlists (name, mode, transition, fit, background, audio) VALUES (?, ?, ?, ?, ?, ?) RETURNING id",
                    presentation,
                ).fetchone()["id"]
            else:
                connection.execute(
                    "UPDATE playlists SET name = ?, mode = ?, transition = ?, fit = ?, background = ?, audio = ?, edit_revision = edit_revision + 1 WHERE id = ?",
                    (*presentation, playlist_id),
                )
                connection.execute("DELETE FROM playlist_items WHERE playlist_id = ?", (playlist_id,))

            previous_items = {item.media_id: item for item in previous.items} if previous is not None else {}
            entries = []
            for index, item in enumerate(playlist.items):
                old_item = previous_items.get(item.media_id)
                fit = values["fit"] if old_item is None or "fit" in playlist.model_fields_set else old_item.fit
                display_format = item.display_format
                if old_item is not None and "display_format" not in item.model_fields_set:
                    display_format = old_item.display_format
                entries.append((
                    playlist_id, item.media_id, index, item.duration_seconds, item.enabled,
                    utc_text(item.starts_at), utc_text(item.ends_at), item.fit or fit, display_format,
                ))
            try:
                connection.executemany("""
                    INSERT INTO playlist_items (
                        playlist_id, media_id, position, duration_seconds, enabled, starts_at, ends_at, fit, display_format
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """, entries)
            except sqlite3.IntegrityError as error:
                if error.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_FOREIGNKEY:
                    raise DomainError(404, "Un média de la playlist est introuvable.") from error
                raise

            if previous is not None and previous.active:
                if previous.mode != playlist.mode:
                    connection.execute("UPDATE player SET seed = ?", (secrets.randbits(63),))
                media_ids = {item.media_id for item in playlist.items}
                cursor = current["id"] if current is not None and current["id"] in media_ids else None
                connection.execute("UPDATE player SET cursor = ? WHERE priority_id IS NULL", (cursor,))
                connection.execute("""
                    UPDATE player SET cursor = NULL WHERE cursor NOT IN (
                        SELECT media_id FROM playlist_items WHERE playlist_id = player.playlist_id
                    )
                """)
            return self._playlist(connection, playlist_id)

    def delete_playlist(self, playlist_id: int) -> None:
        with self.lock, self.catalog.write() as connection:
            if self._playlist(connection, playlist_id).active:
                raise DomainError(409, "Choisissez une autre playlist active avant la suppression.")
            connection.execute("DELETE FROM playlists WHERE id = ?", (playlist_id,))

    def activate(self, playlist_id: int, immediate: bool = False) -> PlayerState:
        with self.lock, self.catalog.write() as connection:
            self._playlist(connection, playlist_id)
            session = self._session(connection)
            if immediate:
                session.clear_priority()
                session.row["command_revision"] += 1
            session.row.update(
                playlist_id=playlist_id, cursor=None, seed=secrets.randbits(63),
                revision=session.row["revision"] + (session.row["priority_id"] is None),
            )
            session.save(connection)
            return self._snapshot(connection, self._session(connection))
