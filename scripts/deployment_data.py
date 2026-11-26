"""Sauvegarde cohérente et restauration confinée au répertoire de données."""

import errno
import os
import shutil
import sqlite3
import tarfile
import tempfile
from contextlib import closing
from pathlib import Path, PurePosixPath


class DeploymentError(RuntimeError):
    pass


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        try:
            os.fsync(fd)
        except OSError as error:
            if error.errno not in (errno.EINVAL, errno.ENOTSUP):
                raise
    finally:
        os.close(fd)


def check_database(path: Path) -> None:
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as connection:
        if connection.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise DeploymentError("La base SQLite est endommagée.")
        if connection.execute("PRAGMA user_version").fetchone()[0] < 1:
            raise DeploymentError("La base ne contient pas de catalogue PiCarousel.")


def backup_data(data: Path, destination: Path) -> None:
    database = data / "catalog.sqlite3"
    check_database(database)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".picarousel-backup-", dir=destination.parent) as directory:
        stage = Path(directory)
        copy = stage / "catalog.sqlite3"
        with closing(sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True)) as source, closing(
            sqlite3.connect(copy)
        ) as target:
            source.backup(target)
        check_database(copy)

        def regular(member: tarfile.TarInfo) -> tarfile.TarInfo:
            if not (member.isfile() or member.isdir()):
                raise DeploymentError(f"Fichier non ordinaire dans les données : {member.name}")
            return member

        archive = stage / "backup.tar.gz"
        with tarfile.open(archive, "w:gz", compresslevel=1) as output:
            output.add(copy, arcname="picarousel/catalog.sqlite3")
            for item in sorted(data.iterdir()):
                if item.name in {"catalog.sqlite3", "catalog.sqlite3-journal", "catalog.sqlite3-wal",
                                 "catalog.sqlite3-shm", ".staging", ".picarousel.lock"} or item.name.startswith(".picarousel-"):
                    continue
                output.add(item, arcname=f"picarousel/{item.name}", filter=regular)
        archive.chmod(0o600)
        with archive.open("rb") as handle:
            os.fsync(handle.fileno())
        # Publication sans écraser une sauvegarde portant déjà le même nom.
        try:
            os.link(archive, destination)
        except OSError as error:
            if error.errno not in (errno.EPERM, errno.ENOTSUP, errno.EXDEV):
                raise
            # FAT/exFAT ne permettent pas les liens durs. Réserver le nom avant le renommage.
            fd = os.open(destination, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.close(fd)
            try:
                archive.replace(destination)
            except BaseException:
                destination.unlink(missing_ok=True)
                raise
        sync_directory(destination.parent)


def unpack_data(archive: Path, stage: Path) -> None:
    seen = set()
    with tarfile.open(archive, "r:*") as source:
        for member in source:
            path = PurePosixPath(member.name)
            if (path.is_absolute() or len(path.parts) < 2 or path.parts[0] != "picarousel"
                    or ".." in path.parts or path in seen
                    or not (member.isfile() or member.isdir())):
                raise DeploymentError(f"Entrée non permise dans la sauvegarde : {member.name}")
            seen.add(path)
            destination = stage.joinpath(*path.parts[1:])
            if member.isdir():
                destination.mkdir(parents=True, exist_ok=True)
            else:
                destination.parent.mkdir(parents=True, exist_ok=True)
                entry = source.extractfile(member)
                with entry, destination.open("xb") as output:
                    shutil.copyfileobj(entry, output)
                    output.flush()
                    os.fsync(output.fileno())
    check_database(stage / "catalog.sqlite3")


def restore_data(data: Path, archive: Path, change_ownership, activate, previous: Path, deactivate=lambda: None) -> None:
    """L’appelant a arrêté l’API. Toute copie déplacée reste disponible."""
    stage = Path(tempfile.mkdtemp(prefix=".picarousel-restore-", dir=data.parent))
    installed = False
    try:
        unpack_data(archive, stage)
        change_ownership(stage)
        for directory, _, _ in os.walk(stage, topdown=False):
            sync_directory(Path(directory))
        if data.exists():
            data.rename(previous)
        try:
            stage.rename(data)
            installed = True
            sync_directory(data.parent)
            activate()
        except BaseException:
            if installed:
                deactivate()
                data.rename(stage)
            if previous.exists():
                previous.rename(data)
            sync_directory(data.parent)
            raise
    finally:
        if not installed:
            shutil.rmtree(stage, ignore_errors=True)
