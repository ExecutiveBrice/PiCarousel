"""Horloge de programmation et dernier état de diffusion publiés localement."""

import json
import logging
import os
import sqlite3
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from threading import Lock


logger = logging.getLogger(__name__)
EARLIEST = datetime(2024, 1, 1, tzinfo=UTC)
LATEST = datetime(2100, 1, 1, tzinfo=UTC)


def read_optional(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except (OSError, UnicodeError):
        return ""


def durable_json(path: Path, payload: str, mode: int = 0o640) -> None:
    file = tempfile.NamedTemporaryFile(dir=path.parent, delete=False, prefix=".picarousel-")
    temporary = Path(file.name)
    try:
        with file:
            file.write(payload.encode())
            if os.name != "nt":
                os.fchmod(file.fileno(), mode)
            file.flush()
            os.fsync(file.fileno())
        temporary.replace(path)
        sync_directory(path.parent)
    finally:
        temporary.unlink(missing_ok=True)


def sync_directory(path: Path) -> None:
    if os.name == "nt":
        return
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class ClockTrust:
    def __init__(self, data_dir: Path, boot_id: str | None = None) -> None:
        self.path = data_dir / "clock-confirmation.json"
        self.boot_id = boot_id if boot_id is not None else read_optional(Path("/proc/sys/kernel/random/boot_id"))
        try:
            self.manual = json.loads(read_optional(self.path))
        except ValueError:
            self.manual = None

    def trusted(self, now: datetime) -> bool:
        if not EARLIEST <= now < LATEST:
            return False
        if not self.boot_id:
            # Système de développement sans le boot ID Linux.
            return True
        manual = self.manual
        if isinstance(manual, dict) and manual.get("boot_id") == self.boot_id:
            monotonic_sample, epoch = manual.get("monotonic"), manual.get("epoch")
            if (isinstance(monotonic_sample, (int, float)) and isinstance(epoch, (int, float))
                    and abs(now.timestamp() - (epoch + time.monotonic() - monotonic_sample)) < 120):
                return True
        synchronized = Path("/run/systemd/timesync/synchronized").exists()
        rtc = read_optional(Path("/sys/class/rtc/rtc0/hctosys")) == "1"
        return synchronized or rtc

    def confirm(self, epoch: int) -> None:
        self.manual = {"boot_id": self.boot_id, "epoch": epoch, "monotonic": time.monotonic()}
        try:
            durable_json(self.path, json.dumps(self.manual))
        except OSError:
            logger.warning("La confirmation de l’heure est conservée en mémoire pour cette session.")


def temperature() -> float | None:
    raw = read_optional(Path("/sys/class/thermal/thermal_zone0/temp"))
    return int(raw) / 1000 if raw.lstrip("-").isdigit() else None


class Fallback:
    def __init__(self, playback) -> None:
        self.path = playback.catalog.data_dir / "kiosk-fallback.json"
        self.playback = playback
        self.lock = Lock()

    def publish(self) -> None:
        # Relire la dernière configuration sous verrou pour que deux requêtes
        # concurrentes ne republient pas leurs résultats dans l’ordre inverse.
        with self.lock:
            try:
                payload = self.playback.fallback_state().model_dump_json()
                if payload != read_optional(self.path):
                    durable_json(self.path, payload, mode=0o644)
            except (OSError, sqlite3.Error):
                logger.warning("Le manifeste de secours précédent est conservé.")
