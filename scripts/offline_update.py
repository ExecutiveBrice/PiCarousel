#!/usr/bin/python3
"""Signe un paquet ou installe une mise à jour demandée par l’administration."""

import argparse
import errno
import fcntl
import hashlib
import json
import os
import re
import shlex
import shutil
import stat
import subprocess
import sys
import tarfile
import time
from pathlib import Path, PurePosixPath
from tempfile import NamedTemporaryFile, TemporaryDirectory


MAGIC = b"PiCarousel-update-v1\n"
MAX_PACKAGE_BYTES = 1024**3
MAX_EXPANDED_BYTES = 2 * 1024**3
MAX_FILES = 4096
DISK_RESERVE_BYTES = 128 * 1024**2
OPENSSL = "/usr/bin/openssl"
INBOX = Path("/var/lib/picarousel/.picarousel-update-package")
PUBLIC_KEY = Path("/etc/picarousel/update-public.pem")
DEPLOYMENT = Path("/etc/picarousel/deployment.json")
STATUS = Path("/var/lib/picarousel-update/status.json")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
REPOSITORY = "ExecutiveBrice/PiCarousel"
LATEST_RELEASE = f"https://api.github.com/repos/{REPOSITORY}/releases/latest"
HOTSPOT = "/usr/libexec/picarousel-hotspot"
VERSION = re.compile(r"v?([0-9]{1,16})\.([0-9]{1,16})\.([0-9]{1,16})")


class OnlineUpdateError(ValueError):
    def __init__(self, stage: str, message: str):
        super().__init__(message)
        self.stage = stage


def version_numbers(value: str) -> tuple[int, ...]:
    match = VERSION.fullmatch(value)
    if not match:
        raise OnlineUpdateError("release", "Numéro de version invalide.")
    return tuple(map(int, match.groups()))


def asset_name(version: str, platform: dict) -> str:
    os_id, release = platform["id"], platform["release"]
    major, minor = platform["python"]
    return f"PiCarousel-{version}-{os_id}{release}-{platform['architecture']}-py{major}{minor}.picarousel-update"


def installed_platform() -> dict:
    release = dict(line.split("=", 1) for line in Path("/etc/os-release").read_text().splitlines() if "=" in line)
    return {"id": shlex.split(release["ID"])[0], "release": shlex.split(release["VERSION_ID"])[0],
            "architecture": "arm64", "python": list(sys.version_info[:2])}


def reboot_pending(record: dict) -> bool:
    if record.get("error") == "reboot":
        return True
    started = record.get("monotonic")
    return (record.get("phase") == "rebooting" and record.get("boot_id") == BOOT_ID.read_text().strip()
            and isinstance(started, (int, float)) and time.monotonic() - started > 120)


def publish(phase: str, digest: str | None = None, error: str | None = None) -> None:
    record = {"phase": phase, "package_digest": digest, "error": error, "boot_id": BOOT_ID.read_text().strip(),
              "monotonic": time.monotonic()}
    handle = NamedTemporaryFile(dir=STATUS.parent, mode="w", encoding="utf-8", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            json.dump(record, handle)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(0o644)
        temporary.replace(STATUS)
        fd = os.open(STATUS.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        temporary.unlink(missing_ok=True)


def sign_bundle(bundle: Path, key: Path, destination: Path) -> None:
    bundle = bundle.resolve()
    if destination.resolve().is_relative_to(bundle) or key.resolve().is_relative_to(bundle):
        raise ValueError("Le fichier de sortie et la clé privée doivent rester hors du dossier du paquet.")
    if not (bundle / "manifest.json").is_file() or not (bundle / "scripts/manage.py").is_file():
        raise ValueError("Préparez d'abord le dossier avec prepare-offline.sh.")
    with TemporaryDirectory(prefix="picarousel-sign-") as directory:
        archive = Path(directory) / "bundle.tar.gz"
        total = count = 0
        with tarfile.open(archive, "w:gz") as writer:
            for path in sorted(bundle.rglob("*")):
                if path.is_symlink() or not (path.is_dir() or path.is_file()):
                    raise ValueError(f"Fichier non admis dans le paquet : {path}")
                if path.is_file():
                    total += path.stat().st_size
                    count += 1
                    if total > MAX_EXPANDED_BYTES or count > MAX_FILES:
                        raise ValueError("Le dossier du paquet dépasse les limites de décompression.")
                    writer.add(path, arcname=path.relative_to(bundle).as_posix(), recursive=False)
        signature = subprocess.check_output(
            [OPENSSL, "dgst", "-sha256", "-sign", key, archive], timeout=300,
        )
        header = MAGIC + len(signature).to_bytes(4, "big") + signature
        if not 1 <= len(signature) <= 8192 or archive.stat().st_size + len(header) > MAX_PACKAGE_BYTES:
            raise ValueError("Le paquet signé dépasse la limite de transfert.")
        with destination.open("xb") as output, archive.open("rb") as source:
            output.write(header)
            shutil.copyfileobj(source, output)


def snapshot_package(work: Path, source_path: Path | None = None) -> str:
    archive = work / "bundle.tar.gz"
    signature_file = work / "signature"
    digest = hashlib.sha256()
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(source_path or INBOX, flags), "rb") as source:
        info = os.fstat(source.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > MAX_PACKAGE_BYTES:
            raise ValueError("Fichier de mise à jour non admis.")
        check_space(work, info.st_size)
        if source.read(len(MAGIC)) != MAGIC:
            raise ValueError("Format du paquet PiCarousel incorrect.")
        signature_size = int.from_bytes(source.read(4), "big")
        if not 1 <= signature_size <= 8192:
            raise ValueError("Taille de signature incorrecte.")
        signature = source.read(signature_size)
        if len(signature) != signature_size:
            raise ValueError("Signature incomplète.")
        signature_file.write_bytes(signature)
        total = len(MAGIC) + 4 + signature_size
        with archive.open("xb") as output:
            while chunk := source.read(1024 * 1024):
                total += len(chunk)
                if total > info.st_size:
                    raise ValueError("La taille du paquet a changé pendant la lecture.")
                digest.update(chunk)
                output.write(chunk)
    if total != info.st_size:
        raise ValueError("Paquet de mise à jour incomplet.")
    return digest.hexdigest()


def verify_package(work: Path, source_path: Path | None = None) -> str:
    try:
        digest = snapshot_package(work, source_path)
    finally:
        (source_path or INBOX).unlink(missing_ok=True)
    subprocess.run(
        [OPENSSL, "dgst", "-sha256", "-verify", PUBLIC_KEY, "-signature", work / "signature", work / "bundle.tar.gz"],
        check=True, timeout=300,
    )
    return digest


def check_space(directory: Path, size: int) -> None:
    if shutil.disk_usage(directory).free - size < DISK_RESERVE_BYTES:
        raise OSError(errno.ENOSPC, "Espace insuffisant pour préparer la mise à jour.")


def extract_bundle(work: Path) -> Path:
    bundle = work / "bundle"
    bundle.mkdir()
    total = 0
    with tarfile.open(work / "bundle.tar.gz", "r|gz") as archive:
        for count, entry in enumerate(archive, 1):
            name = PurePosixPath(entry.name)
            total += entry.size
            if (count > MAX_FILES or total > MAX_EXPANDED_BYTES or entry.size < 0
                    or not entry.isfile() or name.is_absolute() or not name.parts or ".." in name.parts):
                raise ValueError("Contenu d'archive non admis.")
            check_space(bundle, entry.size)
            path = bundle.joinpath(*name.parts)
            path.parent.mkdir(parents=True, exist_ok=True)
            with path.open("xb") as output, archive.extractfile(entry) as source:
                shutil.copyfileobj(source, output)
    return bundle


def fetch(url: str, destination: Path, limit: int, timeout: int) -> None:
    command = ["/usr/bin/curl", "-q", "--fail", "--silent", "--show-error", "--location",
               "--proto", "=https", "--proto-redir", "=https", "--noproxy", "*", "--connect-timeout", "6",
               "--max-time", str(timeout), "--max-filesize", str(limit), "--user-agent", "PiCarousel", url]
    with destination.open("wb") as target, subprocess.Popen(command, stdout=subprocess.PIPE) as transfer:
        try:
            total = 0
            while chunk := transfer.stdout.read(1024 * 1024):
                total += len(chunk)
                if total > limit:
                    raise ValueError("Téléchargement trop volumineux.")
                target.write(chunk)
            if transfer.wait() != 0:
                raise subprocess.CalledProcessError(transfer.returncode, "curl")
        finally:
            if transfer.poll() is None:
                transfer.kill()


def download_update(work: Path, installed_version: str) -> tuple[str | None, str | None]:
    metadata = work / "release.json"
    temporary_wifi = False
    try:
        publish("checking")
        try:
            fetch(LATEST_RELEASE, metadata, 256 * 1024, 10)
        except subprocess.CalledProcessError:
            # Laisser le temps au téléphone de recevoir le 202 avant la coupure du hotspot.
            time.sleep(2)
            temporary_wifi = True
            try:
                subprocess.run([HOTSPOT, "uplink-start"], check=True, timeout=65)
                fetch(LATEST_RELEASE, metadata, 256 * 1024, 15)
            except subprocess.SubprocessError as error:
                raise OnlineUpdateError("network", "Connexion au Wi-Fi Internet ou à GitHub impossible.") from error
        try:
            release = json.loads(metadata.read_text())
            tag = release["tag_name"]
            if release["draft"] or release["prerelease"]:
                raise ValueError("Version non stable.")
            if version_numbers(tag) <= version_numbers(installed_version):
                return None, None
            version = tag.removeprefix("v")
            name = asset_name(version, installed_platform())
            assets = [asset for asset in release["assets"] if asset["name"] == name and asset["state"] == "uploaded"]
            size = assets[0]["size"]
            if type(size) is not int or not 1 <= size <= MAX_PACKAGE_BYTES:
                raise ValueError("Taille du paquet invalide.")
        except (ValueError, KeyError, TypeError, IndexError) as error:
            raise OnlineUpdateError("release", "Paquet signé compatible absent ou release invalide.") from error
        check_space(work, size * 2)
        publish("downloading")
        package = work / name
        try:
            fetch(f"https://github.com/{REPOSITORY}/releases/download/{tag}/{name}", package, size, 240)
            if package.stat().st_size != size:
                raise ValueError("Paquet incomplet.")
        except (ValueError, subprocess.SubprocessError) as error:
            raise OnlineUpdateError("download", "Téléchargement du paquet interrompu.") from error
        publish("verifying")
        try:
            return verify_package(work, package), version
        except (ValueError, subprocess.SubprocessError) as error:
            raise OnlineUpdateError("verify", "Signature ou format du paquet invalide.") from error
    finally:
        if temporary_wifi:
            try:
                subprocess.run([HOTSPOT, "uplink-stop"], check=True, timeout=65)
            except subprocess.SubprocessError as error:
                raise OnlineUpdateError("hotspot", "Le hotspot n’a pas pu être rétabli avant l’installation.") from error


def install_package(*, online: bool = False) -> int:
    digest = None
    stage = "verify"
    try:
        previous = json.loads(STATUS.read_text()) if STATUS.is_file() else {}
        retry_previous_reboot = reboot_pending(previous)
        publish("checking" if online else "verifying")
        with TemporaryDirectory(prefix="package-", dir=STATUS.parent) as directory:
            work = Path(directory)
            version = None
            if online:
                stage = "release"
                installed_version = subprocess.check_output(
                    ["/opt/picarousel/.venv/bin/python", "-I", "-c",
                     "from importlib.metadata import version; print(version('picarousel'))"],
                    text=True, timeout=10,
                ).strip()
                digest, version = download_update(work, installed_version)
                if digest is None and not retry_previous_reboot:
                    publish("current")
                    return 0
            else:
                digest = verify_package(work)
            installed = json.loads(DEPLOYMENT.read_text())
            if online and digest is None:
                digest = previous.get("package_digest")
            retry_reboot = previous.get("package_digest") == digest and retry_previous_reboot
            if installed.get("package_digest") != digest:
                stage = "verify"
                if online and version is None:
                    raise ValueError("La mise à jour précédente ne correspond plus à la version installée.")
                bundle = extract_bundle(work)
                (work / "bundle.tar.gz").unlink()
                if online and json.loads((bundle / "manifest.json").read_text())["version"] != version:
                    raise ValueError("La version signée du paquet ne correspond pas au tag de la release.")
                stage = "install"
                publish("installing", digest)
                subprocess.run(
                    ["/usr/bin/python3", bundle / "scripts/manage.py", "update", "--offline", bundle,
                     "--graphics", installed["graphics"], "--package-digest", digest],
                    check=True,
                )
            elif not retry_reboot:
                publish("current", digest)
                return 0
        stage = "reboot"
        publish("rebooting", digest)
        subprocess.run(["/usr/bin/systemctl", "--no-block", "reboot"], check=True, timeout=10)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, tarfile.TarError) as error:
        print(f"Mise à jour PiCarousel ({stage}) : {error}", flush=True)
        out_of_space = isinstance(error, OSError) and error.errno in {errno.ENOSPC, errno.EDQUOT}
        if isinstance(error, OnlineUpdateError):
            stage = error.stage
        publish("failed", digest, "space" if out_of_space else stage)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    sign = actions.add_parser("sign")
    for name in ("bundle", "key", "destination"):
        sign.add_argument(name, type=Path)
    sign_release = actions.add_parser("sign-release")
    for name in ("bundle", "key", "directory"):
        sign_release.add_argument(name, type=Path)
    actions.add_parser("install")
    actions.add_parser("online")
    args = parser.parse_args()
    if args.action in {"install", "online"}:
        with (STATUS.parent / "lock").open("a") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return 1
            for abandoned in STATUS.parent.glob("package-*"):
                shutil.rmtree(abandoned)
            return install_package(online=args.action == "online")
    try:
        if args.action == "sign-release":
            manifest = json.loads((args.bundle / "manifest.json").read_text())
            version = manifest["version"]
            version_numbers(version)
            name = asset_name(version, manifest["platform"])
            if not re.fullmatch(r"PiCarousel-[0-9.]+-[a-z]+[0-9.]+-arm64-py[0-9]+\.picarousel-update", name):
                raise ValueError("Nom du paquet de release invalide.")
            destination = args.directory / name
        else:
            destination = args.destination
        sign_bundle(args.bundle, args.key, destination)
        if args.action == "sign-release":
            print(destination)
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Paquet PiCarousel : {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
