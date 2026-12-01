#!/usr/bin/python3
"""Signe un paquet hors ligne ou installe un paquet déposé par l'administration."""

import argparse
import errno
import hashlib
import json
import os
import shutil
import stat
import subprocess
import tarfile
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


def publish(phase: str, digest: str | None = None, error: str | None = None) -> None:
    record = {"phase": phase, "package_digest": digest, "error": error, "boot_id": BOOT_ID.read_text().strip()}
    handle = NamedTemporaryFile(dir=STATUS.parent, mode="w", encoding="utf-8", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            json.dump(record, handle)
            handle.flush()
            os.fsync(handle.fileno())
        temporary.chmod(0o644)
        temporary.replace(STATUS)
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


def snapshot_package(work: Path) -> str:
    archive = work / "bundle.tar.gz"
    signature_file = work / "signature"
    digest = hashlib.sha256()
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | getattr(os, "O_BINARY", 0)
    with os.fdopen(os.open(INBOX, flags), "rb") as source:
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


def verify_package(work: Path) -> str:
    try:
        digest = snapshot_package(work)
    finally:
        INBOX.unlink(missing_ok=True)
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


def install_package() -> int:
    digest = None
    stage = "verify"
    try:
        previous = json.loads(STATUS.read_text()) if STATUS.is_file() else {}
        publish("verifying")
        with TemporaryDirectory(prefix="package-", dir=STATUS.parent) as directory:
            work = Path(directory)
            digest = verify_package(work)
            installed = json.loads(DEPLOYMENT.read_text())
            retry_reboot = previous.get("package_digest") == digest and previous.get("error") == "reboot"
            if installed.get("package_digest") != digest:
                bundle = extract_bundle(work)
                (work / "bundle.tar.gz").unlink()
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
    except (OSError, ValueError, KeyError, subprocess.SubprocessError, tarfile.TarError) as error:
        print(f"Mise à jour PiCarousel ({stage}) : {error}", flush=True)
        out_of_space = isinstance(error, OSError) and error.errno in {errno.ENOSPC, errno.EDQUOT}
        publish("failed", digest, "space" if out_of_space else stage)
        return 1
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    actions = parser.add_subparsers(dest="action", required=True)
    sign = actions.add_parser("sign")
    for name in ("bundle", "key", "destination"):
        sign.add_argument(name, type=Path)
    actions.add_parser("install")
    args = parser.parse_args()
    if args.action == "install":
        return install_package()
    try:
        sign_bundle(args.bundle, args.key, args.destination)
    except (OSError, ValueError, subprocess.SubprocessError) as error:
        parser.exit(1, f"Paquet PiCarousel : {error}\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
