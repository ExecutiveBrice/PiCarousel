#!/usr/bin/python3
"""Installation native et maintenance de PiCarousel."""

import sys

if sys.version_info < (3, 11):
    sys.exit("PiCarousel nécessite Python 3.11 ou supérieur sur Raspberry Pi OS Bookworm.")

import argparse
import contextlib
import fcntl
import hashlib
import json
import os
import pwd
import re
import runpy
import secrets
import shlex
import shutil
import stat
import sqlite3
import subprocess
import tarfile
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from urllib.request import ProxyHandler, Request, build_opener

from deployment_data import DeploymentError, backup_data, check_database, restore_data, sync_directory


SOURCE = Path(__file__).resolve().parents[1]
APP = Path("/opt/picarousel")
CONFIG = Path("/etc/picarousel")
DATA = Path("/var/lib/picarousel")
BACKUPS = Path("/var/backups/picarousel")
KIOSK_HOME = Path("/var/lib/picarousel-kiosk")
ACTIVE = APP / ".venv"
HOTSPOT = Path("/usr/libexec/picarousel-hotspot")
HOTSPOT_DATA = Path("/var/lib/picarousel-hotspot")
# Ancien fichier géré, conservé dans les instantanés pour permettre un retour arrière.
HOTSPOT_DNS = Path("/etc/NetworkManager/dnsmasq-shared.d/picarousel.conf")
ENV_FILE = CONFIG / "picarousel.env"
STATE = CONFIG / "deployment.json"
API = "picarousel.service"
SOCKET = "picarousel-hotspot.socket"
RECOVERY = "picarousel-hotspot-recover.service"
WATCH = "picarousel-hotspot-watch.timer"
UPDATE_STATUS = Path("/var/lib/picarousel-update")
LIGHTDM = Path("/etc/systemd/system/lightdm.service.d/90-picarousel.conf")
DISPLAY_ALIAS = Path("/etc/systemd/system/display-manager.service")
NGINX_RESTART = Path("/etc/systemd/system/nginx.service.d/90-picarousel.conf")
NM_RESTART = Path("/etc/systemd/system/NetworkManager.service.d/90-picarousel.conf")
SLEEP = Path("/etc/systemd/sleep.conf.d/90-picarousel.conf")
VHOST = Path("/etc/nginx/sites-available/picarousel")
SITE_LINK = Path("/etc/nginx/sites-enabled/picarousel")
DEFAULT_SITE = Path("/etc/nginx/sites-enabled/default")
UNITS = ("picarousel.service", "picarousel-hotspot.socket",
         "picarousel-hotspot@.service", "picarousel-hotspot-recover.service",
         "picarousel-hotspot-watch.service", WATCH, "picarousel-update.service", "picarousel-update-online.service")
SYSTEM_UNITS = Path("/etc/systemd/system")
KIOSK_UNIT = Path("/etc/systemd/user/picarousel-kiosk.service")
POLKIT = Path("/etc/polkit-1/rules.d/49-picarousel-system.rules")
DESKTOPS = (
    Path("/usr/share/xsessions/picarousel-x11.desktop"),
    Path("/usr/share/wayland-sessions/picarousel-wayland.desktop"),
)
PACKAGES = (
    "python3-venv", "ca-certificates", "curl", "chromium", "nginx", "openssl",
    "network-manager", "dnsmasq-base", "ffmpeg", "qrencode", "polkitd",
    "lightdm", "lightdm-gtk-greeter", "libpam-systemd", "dbus-user-session",
    "labwc", "openbox", "xserver-xorg", "x11-xserver-utils",
    "fonts-dejavu-core", "libgl1-mesa-dri", "pipewire-audio", "iw", "raspi-config", "acl",
)


def run(*argv, capture=False, check=True, timeout=None):
    return subprocess.run(
        [str(arg) for arg in argv], check=check, text=True, capture_output=capture, timeout=timeout,
        env={**os.environ, "LC_ALL": "C.UTF-8", "DEBIAN_FRONTEND": "noninteractive"},
    )


def output(*argv) -> str:
    return run(*argv, capture=True).stdout.strip()


def root_directory(path: Path, mode: int = 0o755) -> None:
    if path.is_symlink():
        raise DeploymentError(f"Répertoire de déploiement symbolique refusé : {path}")
    path.mkdir(mode=mode, parents=True, exist_ok=True)
    path.chmod(mode)


def write(path: Path, data: str | bytes, mode: int = 0o644) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as handle:
        temporary = Path(handle.name)
        try:
            handle.write(data.encode() if isinstance(data, str) else data)
            handle.flush()
            os.fsync(handle.fileno())
            temporary.chmod(mode)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)
    sync_directory(path.parent)


def link(path: Path, target: str | Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}-{secrets.token_hex(4)}")
    temporary.symlink_to(target)
    try:
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)
    sync_directory(path.parent)


def install_file(source: Path, destination: Path, mode: int = 0o644) -> None:
    write(destination, source.read_bytes(), mode)


def json_write(path: Path, obj: dict) -> None:
    write(path, json.dumps(obj, indent=2) + "\n", 0o600)


def stamp() -> str:
    return datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ") + "-" + secrets.token_hex(3)


def platform() -> dict:
    version_file = Path("/etc/os-release")
    os_release = dict(
        (key, shlex.split(value)[0])
        for line in version_file.read_text().splitlines() if "=" in line and not line.startswith("#")
        for key, value in (line.split("=", 1),) if value
    ) if version_file.is_file() else {}
    model_file = Path("/proc/device-tree/model")
    model = model_file.read_text().strip("\0") if model_file.is_file() else ""
    if not model.startswith("Raspberry Pi") or not Path("/etc/rpi-issue").is_file():
        raise DeploymentError("Raspberry Pi OS est requis sur un Raspberry Pi.")
    architecture = output("dpkg", "--print-architecture")
    release = os_release.get("VERSION_ID", "")
    if os_release.get("ID") not in {"debian", "raspbian"} or not re.match(r"^(1[2-9]|[2-9][0-9])(?:\.|$)", release):
        raise DeploymentError("Raspberry Pi OS Bookworm (12) ou supérieur est requis.")
    if architecture != "arm64" or sys.version_info < (3, 11) or not Path("/run/systemd/system").is_dir():
        raise DeploymentError("Utilisez Raspberry Pi OS 64 bits, Python 3.11 ou supérieur et systemd.")
    return {"architecture": architecture, "release": release, "id": os_release["ID"],
            "codename": os_release.get("VERSION_CODENAME", ""), "python": list(sys.version_info[:2])}


def managed_files() -> list[Path]:
    return [
        VHOST, SITE_LINK, DEFAULT_SITE, LIGHTDM, DISPLAY_ALIAS, SLEEP, NGINX_RESTART, NM_RESTART, KIOSK_UNIT, POLKIT,
        HOTSPOT, HOTSPOT_DNS,
        *DESKTOPS, *(SYSTEM_UNITS / unit for unit in UNITS),
        CONFIG / "lightdm.conf", CONFIG / "labwc/autostart", CONFIG / "labwc/shutdown",
        APP / "bin/start-kiosk", APP / "bin/kiosk-session", APP / "bin/kiosk-watchdog.py", STATE,
        APP / "bin/offline-update.py",
        *(APP / "kiosk" / filename for filename in ("player.html", "player.js", "site.css", "icon.svg")),
        SYSTEM_UNITS.parent / "journald.conf.d/90-picarousel.conf",
    ]


def snapshot_configs(directory: Path) -> None:
    files = directory / "config"
    files.mkdir(mode=0o700)
    items = []
    for index, path in enumerate(managed_files()):
        if path.is_symlink():
            items.append({"path": str(path), "link": os.readlink(path)})
        elif path.is_file():
            shutil.copy2(path, files / str(index))
            items.append({"path": str(path), "file": str(index), "mode": stat.S_IMODE(path.stat().st_mode)})
        else:
            items.append({"path": str(path)})
    json_write(directory / "files.json", {"items": items})


def restore_configs(directory: Path) -> None:
    allowed = set(managed_files())
    for item in json.loads((directory / "files.json").read_text())["items"]:
        path = Path(item["path"])
        if path not in allowed:
            raise DeploymentError("Le journal de déploiement contient un chemin inconnu.")
        if "link" in item:
            link(path, item["link"])
        elif "file" in item:
            archive = directory / "config" / item["file"]
            install_file(archive, path, item["mode"])
        else:
            path.unlink(missing_ok=True)


def hash_file(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def validate_bundle(bundle: Path, target: dict) -> None:
    manifest_path = bundle / "manifest.json"
    if manifest_path.is_symlink() or any((bundle / name).is_symlink() for name in ("debs", "wheels")):
        raise DeploymentError("Un lien symbolique est interdit dans le paquet hors ligne.")
    manifest = json.loads(manifest_path.read_text())
    if manifest["platform"] != target:
        raise DeploymentError("Le paquet hors ligne ne correspond pas à cet OS, cette architecture ou ce Python.")
    for name, digest in manifest["sha256"].items():
        relative = Path(name)
        path = bundle / relative
        if (relative.is_absolute() or ".." in relative.parts or path.resolve() != path.absolute()
                or not path.is_file() or hash_file(path) != digest):
            raise DeploymentError("Paquet hors ligne incomplet ou modifié.")

    local_packages = [*(bundle / "debs").glob("*.deb"), *(bundle / "wheels").glob("*.whl")]
    if any(str(path.relative_to(bundle)) not in manifest["sha256"] for path in local_packages):
        raise DeploymentError("Un paquet local est absent du manifeste hors ligne.")


def dependencies(bundle: Path | None, target: dict) -> None:
    if bundle is None:
        run("apt-get", "update")
        run("apt-get", "-y", "--no-install-recommends", "install", *PACKAGES)
    else:
        validate_bundle(bundle, target)
        packages = sorted((bundle / "debs").glob("*.deb"))
        run("apt-get", "-y", "--no-download", "--no-install-recommends", "install", *PACKAGES, *packages)


def prepare_bundle(destination: Path, target: dict) -> None:
    destination.mkdir(mode=0o755)
    debs = destination / "debs"
    debs.mkdir(mode=0o755)
    run("apt-get", "update")
    run("apt-get", "-o", f"Dir::Cache::archives={debs}/", "-y", "--download-only",
        "--no-install-recommends", "install", *PACKAGES)
    run("apt-get", "-y", "--no-install-recommends", "install", "python3-venv")
    # La venv de préparation n’est pas incluse dans l’archive transférée.
    with tempfile.TemporaryDirectory(prefix="picarousel-wheel-build-") as directory:
        build = Path(directory)
        run(sys.executable, "-m", "venv", build)
        run(build / "bin/python", "-m", "pip", "wheel", "--wheel-dir", destination / "wheels", SOURCE)
    ignore = shutil.ignore_patterns("__pycache__", "*.pyc")
    for folder in ("scripts", "deploy"):
        shutil.copytree(SOURCE / folder, destination / folder, ignore=ignore)
    for filename in (
        "README.md", "INSTALLATION.md", "USER_GUIDE.md", "CHANGELOG.md", "AUDIT.md", "TEST_REPORT.md",
        "ARCHITECTURE.md", "SPECIFICATIONS.md", "ROADMAP.md", "ROBUSTESSE.md", "NETWORK_VALIDATION.md",
        "VALIDATION_RASPBERRY_PI.md", "RECETTE_FONCTIONNELLE.md", "MISE_EN_PRODUCTION.md",
    ):
        shutil.copy2(SOURCE / filename, destination / filename)
    digest = {
        str(path.relative_to(destination)): hash_file(path) for path in destination.rglob("*")
        if path.is_file() and (path.suffix != ".lock" and "partial" not in path.relative_to(destination).parts
                               and path.name != "lock")
    }
    version = runpy.run_path(str(SOURCE / "src/picarousel/__init__.py"))["__version__"]
    json_write(destination / "manifest.json", {"version": version, "platform": target, "sha256": digest})
    print(f"Paquet prêt : {destination}")


def release(bundle: Path | None) -> Path:
    checksum = hashlib.sha256()
    if bundle:
        checksum.update((bundle / "manifest.json").read_bytes())
    else:
        paths = [SOURCE / "pyproject.toml", SOURCE / "README.md", *sorted((SOURCE / "src/picarousel").rglob("*"))]
        for path in paths:
            if path.is_file() and "__pycache__" not in path.parts:
                checksum.update(str(path.relative_to(SOURCE)).encode())
                checksum.update(path.read_bytes())
    checksum.update(sys.version.encode())
    root_directory(APP)
    root_directory(APP / "releases")
    target = APP / "releases" / checksum.hexdigest()[:20]
    target.mkdir(mode=0o755, exist_ok=True)
    if not (target / ".ready").is_file():
        run(sys.executable, "-m", "venv", target)
        if bundle:
            run(target / "bin/python", "-m", "pip", "--disable-pip-version-check", "install",
                "--no-index", "--find-links", bundle / "wheels", "picarousel")
        else:
            run(target / "bin/python", "-m", "pip", "--disable-pip-version-check", "install", SOURCE)
        run(target / "bin/python", "-m", "pip", "--disable-pip-version-check", "check")
        run(target / "bin/python", "-c", "from picarousel.app import app; assert app.title == 'PiCarousel'")
        write(target / ".ready", "ok\n")
    return target


def ensure_user(name: str, *, graphical=False) -> None:
    try:
        account = pwd.getpwnam(name)
    except KeyError:
        if graphical:
            run("useradd", "--user-group", "--create-home", "--home-dir", KIOSK_HOME,
                "--shell", "/bin/sh", name)
        else:
            run("useradd", "--system", "--user-group", "--no-create-home", "--shell", "/usr/sbin/nologin", name)
        account = pwd.getpwnam(name)
    if account.pw_uid == 0 or (graphical and Path(account.pw_dir) != KIOSK_HOME):
        raise DeploymentError(f"Le compte {name} existe avec une configuration incompatible.")


def account_permissions(path: Path) -> None:
    user = pwd.getpwnam("picarousel")
    for root, dirs, files in os.walk(path, followlinks=False):
        root_path = Path(root)
        os.chown(root_path, user.pw_uid, user.pw_gid, follow_symlinks=False)
        root_path.chmod(0o750)
        for filename in (*dirs, *files):
            child = root_path / filename
            os.chown(child, user.pw_uid, user.pw_gid, follow_symlinks=False)
            if child.is_file() and not child.is_symlink():
                child.chmod(0o644 if child.relative_to(path).parts[0] in ("media", "kiosk-fallback.json") else 0o640)
    # Nginx ne reçoit que le droit de traversée vers les originaux et le
    # manifeste. La base et le répertoire des imports restent privés.
    originals = path / "media"
    originals.mkdir(exist_ok=True)
    os.chown(originals, user.pw_uid, user.pw_gid)
    originals.chmod(0o750)
    run("setfacl", "-m", "u:www-data:--x", path, originals)


def validate_data_dir() -> None:
    if not ENV_FILE.exists():
        return
    for line in ENV_FILE.read_text().splitlines():
        key, sep, value = line.partition("=")
        if key.strip() == "PICAROUSEL_DATA_DIR" and sep and shlex.split(value) != [str(DATA)]:
            raise DeploymentError(f"Cet installateur utilise le répertoire {DATA}. Migrez la configuration personnalisée d’abord.")


def graphics(requested: str) -> str:
    if requested != "auto":
        return requested
    if STATE.is_file():
        return json.loads(STATE.read_text())["graphics"]
    session = os.environ.get("XDG_SESSION_TYPE")
    if session in {"wayland", "x11"}:
        return session
    config = Path("/etc/lightdm/lightdm.conf")
    values = config.read_text() if config.is_file() else ""
    configured = re.findall(r"^\s*(?:user-session|autologin-session)\s*=\s*(\S+)", values, flags=re.M)
    if any((Path("/usr/share/xsessions") / (name + ".desktop")).is_file()
           and not (Path("/usr/share/wayland-sessions") / (name + ".desktop")).is_file()
           for name in configured):
        return "x11"
    return "wayland" if shutil.which("labwc") else "x11"


def setup_graphics(mode: str) -> None:
    for path, name, command in (
        (DESKTOPS[0], "PiCarousel (X11)", "/opt/picarousel/bin/kiosk-session x11"),
        (DESKTOPS[1], "PiCarousel (Wayland)", "/usr/bin/labwc -C /etc/picarousel/labwc"),
    ):
        write(path, f"[Desktop Entry]\nName={name}\nExec={command}\nType=Application\n")
    write(CONFIG / "labwc/autostart", "#!/bin/sh\n/opt/picarousel/bin/kiosk-session wayland &\n", 0o755)
    write(CONFIG / "labwc/shutdown", "#!/bin/sh\nsystemctl --user stop picarousel-kiosk.service\n", 0o755)
    write(CONFIG / "lightdm.conf", f"""[LightDM]
sessions-directory=/usr/share/lightdm/sessions:/usr/share/xsessions:/usr/share/wayland-sessions
[Seat:*]
greeter-session=lightdm-gtk-greeter
autologin-user=picarousel-kiosk
autologin-user-timeout=0
autologin-session=picarousel-{mode}
allow-guest=false
""")
    write(LIGHTDM, "[Service]\nExecStart=\nExecStart=/usr/sbin/lightdm --config=/etc/picarousel/lightdm.conf\n"
                   "Restart=on-failure\nRestartSec=3s\n")
    for path in (NGINX_RESTART, NM_RESTART):
        write(path, "[Service]\nRestart=on-failure\nRestartSec=3s\n")
    write(SLEEP, "[Sleep]\nAllowSuspend=no\nAllowHibernation=no\nAllowHybridSleep=no\nAllowSuspendThenHibernate=no\n")
    run("lightdm", "--show-config", "--config=/etc/picarousel/lightdm.conf", capture=True)


def install_kiosk_assets(candidate: Path) -> None:
    web = Path(output(candidate / "bin/python", "-c",
        "from pathlib import Path; import picarousel; print(Path(picarousel.__file__).parent / 'web')"))
    for name in ("player.html", "assets/player.js", "assets/site.css", "assets/icon.svg"):
        install_file(web / name, APP / "kiosk" / Path(name).name)
    write(SYSTEM_UNITS.parent / "journald.conf.d/90-picarousel.conf", """[Journal]
Storage=volatile
RuntimeMaxUse=24M
RuntimeMaxFileSize=4M
RateLimitIntervalSec=30s
RateLimitBurst=250
""")


def service_active(unit: str) -> bool:
    return run("systemctl", "is-active", "--quiet", unit, check=False).returncode == 0


def request(path: str, *, base: str = "http://127.0.0.1") -> bytes:
    # Les sondes locales passent directement par Nginx.
    with build_opener(ProxyHandler({})).open(Request(base + path), timeout=3) as response:
        return response.read()


def health() -> None:
    for _ in range(25):
        try:
            if json.loads(request("/api/v1/health")) == {"status": "ok"} and service_active(API):
                return
        except (OSError, ValueError):
            pass
        time.sleep(1)
    raise DeploymentError("L’API ne répond pas à travers Nginx. Consultez diagnostic.sh.")


def verify_kiosk() -> None:
    try:
        page = request("/player")
        fallback = json.loads(request("/api/v1/kiosk/fallback"))
        if b"/assets/player.js" in page and isinstance(fallback, dict) and isinstance(fallback.get("queue"), list):
            return
    except (OSError, ValueError):
        pass
    raise DeploymentError("Nginx ne sert pas la page ou le manifeste de secours du kiosque.")


def generate_enrollment() -> None:
    hotspot = json.loads(request("/api/v1/settings/hotspot"))
    if not hotspot["active"]:
        raise DeploymentError("Le profil Wi-Fi n’est pas actif sur 192.168.4.1.")
    root_directory(CONFIG / "enrollment", 0o700)
    for kind in ("wifi", "admin"):
        image = request(f"/api/v1/settings/hotspot/qr/{kind}")
        if not image.startswith(b"\x89PNG\r\n\x1a\n"):
            raise DeploymentError("Impossible de vérifier le QR code local.")
        write(CONFIG / "enrollment" / f"{kind}.png", image, 0o600)


def activate_app() -> None:
    run("systemctl", "start", API)
    health()


def previous_data() -> Path:
    return DATA.with_name(DATA.name + ".previous-" + stamp())


def configure_wifi_country(country: str | None) -> None:
    if country is None:
        result = run("raspi-config", "nonint", "get_wifi_country", capture=True, check=False)
        if result.returncode == 0 and re.fullmatch(r"[A-Z]{2}", result.stdout.strip()):
            return
        if not sys.stdin.isatty():
            raise DeploymentError("Indiquez le pays Wi-Fi avec --wifi-country CODE.")
        country = input("Code du pays Wi-Fi (ISO à deux lettres) : ").strip()
    country = country.upper()
    if not re.fullmatch(r"[A-Z]{2}", country):
        raise DeploymentError("Code de pays Wi-Fi invalide.")
    run("raspi-config", "nonint", "do_wifi_country", country)


def wifi_interface(requested: str | None) -> str:
    if requested:
        return requested
    managed = HOTSPOT_DATA / "active.json"
    if managed.is_file():
        return json.loads(managed.read_text())["interface"]
    devices = output("nmcli", "-t", "--escape", "no", "-f", "DEVICE,TYPE", "device", "status")
    candidates = [line.partition(":")[0] for line in devices.splitlines() if line.endswith(":wifi")]
    if not candidates:
        raise DeploymentError("Aucune interface Wi-Fi détectée.")
    return "wlan0" if "wlan0" in candidates else candidates[0]


def install_or_update(args, target: dict) -> None:
    bundle = args.offline or (SOURCE if (SOURCE / "manifest.json").is_file() else None)
    if (BACKUPS / "pending-update").is_file():
        raise DeploymentError("Une bascule a été interrompue. Exécutez update.sh --rollback avant de réessayer.")
    if args.action == "update" and not ACTIVE.exists():
        raise DeploymentError("PiCarousel doit être installé avant une mise à jour.")
    dependencies(bundle, target)
    assets = bundle or SOURCE
    before = json.loads(STATE.read_text()) if STATE.is_file() else {}
    mode = graphics(args.graphics)
    run("systemctl", "start", "NetworkManager.service")
    configure_wifi_country(args.wifi_country)
    interface = wifi_interface(args.wifi_interface or before.get("interface"))
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}", interface) or interface.startswith("-"):
        raise DeploymentError("Nom d’interface Wi-Fi invalide.")
    for name in ("picarousel", "picarousel-kiosk"):
        ensure_user(name, graphical=name == "picarousel-kiosk")
    root_directory(CONFIG)
    root_directory(BACKUPS, 0o700)
    root_directory(DATA, 0o750)
    validate_data_dir()
    candidate = release(bundle)

    record = BACKUPS / ("deployment-" + stamp())
    record.mkdir(mode=0o700)
    snapshot_configs(record)
    runtime = {
        "api_active": service_active(API), "nginx_active": service_active("nginx.service"),
        "socket_enabled": run("systemctl", "is-enabled", "--quiet", SOCKET, check=False).returncode == 0,
        "recovery_enabled": run("systemctl", "is-enabled", "--quiet", RECOVERY, check=False).returncode == 0,
        "watch_enabled": run("systemctl", "is-enabled", "--quiet", WATCH, check=False).returncode == 0,
        "api_enabled": run("systemctl", "is-enabled", "--quiet", API, check=False).returncode == 0,
        "nginx_enabled": run("systemctl", "is-enabled", "--quiet", "nginx.service", check=False).returncode == 0,
        "boot_target": output("systemctl", "get-default"),
        "active_link": os.readlink(ACTIVE) if ACTIVE.is_symlink() else None,
        "legacy": str(APP / "releases" / ("legacy-" + stamp())) if ACTIVE.is_dir() and not ACTIVE.is_symlink() else None,
        "hotspot_installed": (HOTSPOT_DATA / "active.json").is_file(),
    }
    json_write(record / "runtime.json", runtime)
    changed = False
    try:
        if runtime["api_active"]:
            run("systemctl", "stop", API)
        if (DATA / "catalog.sqlite3").is_file():
            backup_data(DATA, record / "data.tar.gz")
        elif any(directory.is_dir() and any(directory.iterdir()) for directory in (DATA / "media", DATA / "thumbnails")):
            raise DeploymentError("Catalogue absent alors que des médias existent. Restaurez le catalogue avant de démarrer.")
        write(BACKUPS / "pending-update", str(record) + "\n", 0o600)
        changed = True
        if runtime["legacy"]:
            ACTIVE.rename(runtime["legacy"])
        link(ACTIVE, candidate)
        account_permissions(DATA)
        for unit in UNITS:
            install_file(assets / "deploy/systemd" / unit, SYSTEM_UNITS / unit)
        install_file(assets / "deploy/systemd/picarousel-kiosk.service", KIOSK_UNIT)
        install_file(assets / "scripts/start-kiosk.sh", APP / "bin/start-kiosk", 0o755)
        install_file(assets / "scripts/kiosk-session.sh", APP / "bin/kiosk-session", 0o755)
        install_file(assets / "scripts/kiosk_watchdog.py", APP / "bin/kiosk-watchdog.py")
        install_file(assets / "scripts/offline_update.py", APP / "bin/offline-update.py")
        install_kiosk_assets(candidate)
        install_file(assets / "deploy/nginx/picarousel.conf", VHOST)
        disable_default = DEFAULT_SITE.is_symlink() and DEFAULT_SITE.resolve() == Path("/etc/nginx/sites-available/default")
        if disable_default:
            DEFAULT_SITE.unlink()
        link(SITE_LINK, VHOST)
        run("nginx", "-t")
        setup_graphics(mode)
        alias_owned = not DISPLAY_ALIAS.exists()
        if alias_owned:
            unit = Path(output("systemctl", "show", "-p", "FragmentPath", "--value", "lightdm.service"))
            if not unit.is_file():
                raise DeploymentError("Unité LightDM introuvable.")
            link(DISPLAY_ALIAS, unit)
        elif DISPLAY_ALIAS.resolve().name != "lightdm.service":
            raise DeploymentError("Un autre gestionnaire d’affichage occupe display-manager.service.")
        run("systemctl", "daemon-reload")
        run("sh", assets / "deploy/network/install-hotspot.sh", interface)
        run("systemctl", "start", "nginx.service")
        run("systemctl", "reload", "nginx.service")
        activate_app()
        verify_kiosk()
        generate_enrollment()
        run("systemctl", "enable", API, "nginx.service")
        run("systemctl", "set-default", "graphical.target")
        json_write(STATE, {"graphics": mode, "interface": interface,
                           "package_digest": getattr(args, "package_digest", None),
                           "boot_target": before.get("boot_target", runtime["boot_target"]),
                           "default_site_removed": disable_default or before.get("default_site_removed", False),
                           "display_alias_owned": alias_owned or before.get("display_alias_owned", False)})
        if args.action == "update":
            write(BACKUPS / "last-update", str(record) + "\n", 0o600)
        (BACKUPS / "pending-update").unlink()
    except BaseException:
        if changed:
            rollback(record)
            (BACKUPS / "pending-update").unlink(missing_ok=True)
        elif runtime["api_active"]:
            activate_app()
        raise
    print("PiCarousel est disponible sur http://192.168.4.1/. Redémarrez pour ouvrir le kiosque.")
    print("QR codes : /etc/picarousel/enrollment/")


def set_enabled(unit: str, enabled: bool) -> None:
    run("systemctl", "enable" if enabled else "disable", unit)


def stop_kiosk() -> None:
    try:
        uid = pwd.getpwnam("picarousel-kiosk").pw_uid
    except KeyError:
        return
    runtime = Path(f"/run/user/{uid}")
    if (runtime / "bus").exists():
        run("runuser", "-u", "picarousel-kiosk", "--", "env", f"XDG_RUNTIME_DIR={runtime}",
            f"DBUS_SESSION_BUS_ADDRESS=unix:path={runtime}/bus", "systemctl", "--user", "stop",
            "picarousel-kiosk.service", check=False)


def stop_hotspot() -> None:
    run("systemctl", "stop", SOCKET, WATCH, "picarousel-hotspot-watch.service", check=False)
    for pattern in ("picarousel-hotspot-apply-*", "picarousel-hotspot-expire-*"):
        run("systemctl", "stop", pattern + ".timer", check=False)
        run("systemctl", "stop", pattern + ".service", check=False)


def rollback(record: Path) -> None:
    runtime = json.loads((record / "runtime.json").read_text())
    run("systemctl", "stop", API, check=False)
    if not runtime["hotspot_installed"] and HOTSPOT.is_file() and (HOTSPOT_DATA / "active.json").is_file():
        stop_hotspot()
        run(HOTSPOT, "uninstall")
    # Une unité doit encore exister lorsque systemd retire ses liens d’activation.
    for unit, name in ((API, "api_enabled"), (SOCKET, "socket_enabled"), (RECOVERY, "recovery_enabled"), (WATCH, "watch_enabled")):
        if not runtime.get(name):
            run("systemctl", "disable", unit, check=False)
    if runtime["legacy"] and Path(runtime["legacy"]).is_dir():
        if ACTIVE.is_symlink():
            ACTIVE.unlink()
        if not ACTIVE.exists():
            Path(runtime["legacy"]).rename(ACTIVE)
    elif runtime["active_link"] and (ACTIVE.is_symlink() or not ACTIVE.exists()):
        link(ACTIVE, runtime["active_link"])
    elif ACTIVE.is_symlink() and not runtime["active_link"]:
        ACTIVE.unlink()

    restore_configs(record)
    run("systemctl", "daemon-reload")
    run("systemctl", "set-default", runtime["boot_target"])
    for unit, name in ((API, "api_enabled"), (SOCKET, "socket_enabled"), (RECOVERY, "recovery_enabled"),
                       (WATCH, "watch_enabled"), ("nginx.service", "nginx_enabled")):
        if runtime.get(name):
            set_enabled(unit, True)
    if not runtime["nginx_enabled"]:
        run("systemctl", "disable", "nginx.service", check=False)
    if runtime["socket_enabled"]:
        run("systemctl", "start", SOCKET)
    if runtime.get("watch_enabled"):
        run("systemctl", "start", WATCH)
    if runtime["nginx_active"]:
        run("nginx", "-t")
        run("systemctl", "start", "nginx.service")
        run("systemctl", "reload", "nginx.service")
    else:
        run("systemctl", "stop", "nginx.service", check=False)
    archive = record / "data.tar.gz"
    if archive.is_file():
        prior = previous_data()
        restore_data(DATA, archive, account_permissions, lambda: None, prior)
        print(f"Données avant retour arrière conservées dans {prior}")
    if runtime["api_active"]:
        run("systemctl", "start", API)


def manual_rollback() -> None:
    marker = BACKUPS / "pending-update"
    if not marker.is_file():
        marker = BACKUPS / "last-update"
    if not marker.is_file():
        raise DeploymentError("Aucune mise à jour sauvegardée.")
    record = Path(marker.read_text().strip())
    if record.parent != BACKUPS or not record.name.startswith("deployment-"):
        raise DeploymentError("Référence de sauvegarde invalide.")
    rollback(record)
    if service_active(API):
        health()
    marker.unlink()
    print("La version précédente a été restaurée.")


@contextlib.contextmanager
def quiesced():
    running = service_active(API)
    if running:
        run("systemctl", "stop", API)
    try:
        yield
    finally:
        if running:
            activate_app()


def backup(destination: Path | None) -> None:
    validate_data_dir()
    root_directory(BACKUPS, 0o700)
    destination = destination or BACKUPS / f"data-{stamp()}.tar.gz"
    if destination.resolve().is_relative_to(DATA.resolve()):
        raise DeploymentError("Placez la sauvegarde en dehors du répertoire des médias.")
    with quiesced():
        backup_data(DATA, destination)
    print(f"Sauvegarde créée : {destination}")


def restore(archive: Path) -> None:
    validate_data_dir()
    before = previous_data()
    was_running = service_active(API)
    run("systemctl", "stop", API)
    try:
        restore_data(DATA, archive, account_permissions, activate_app, before,
                     deactivate=lambda: run("systemctl", "stop", API))
    except BaseException:
        if was_running:
            activate_app()
        raise
    print(f"Restauration terminée. Anciennes données conservées dans {before}.")


def uninstall(purge_data: bool) -> None:
    if not STATE.is_file():
        raise DeploymentError("Le déploiement automatisé de PiCarousel est introuvable.")
    state = json.loads(STATE.read_text())
    if (BACKUPS / "pending-update").exists():
        raise DeploymentError("Rétablissez le dernier déploiement avec update.sh --rollback.")
    if ACTIVE.exists() and not ACTIVE.is_symlink():
        raise DeploymentError("Le chemin de la version active a été modifié manuellement.")
    stop_kiosk()
    run("systemctl", "disable", "--now", API, check=False)
    stop_hotspot()
    run("systemctl", "disable", SOCKET, RECOVERY, WATCH, check=False)
    if HOTSPOT.is_file():
        run(HOTSPOT, "uninstall")
    for path in managed_files():
        if path not in {DEFAULT_SITE, DISPLAY_ALIAS, STATE}:
            path.unlink(missing_ok=True)
    if state["default_site_removed"] and not DEFAULT_SITE.exists() and not DEFAULT_SITE.is_symlink():
        link(DEFAULT_SITE, "/etc/nginx/sites-available/default")
    if state["display_alias_owned"] and DISPLAY_ALIAS.is_symlink() and DISPLAY_ALIAS.resolve().name == "lightdm.service":
        DISPLAY_ALIAS.unlink()
    run("nginx", "-t")
    if service_active("nginx.service"):
        run("systemctl", "reload", "nginx.service")
    run("systemctl", "daemon-reload")
    if output("systemctl", "get-default") == "graphical.target":
        run("systemctl", "set-default", state["boot_target"])
    STATE.unlink(missing_ok=True)
    (BACKUPS / "last-update").unlink(missing_ok=True)
    ACTIVE.unlink(missing_ok=True)
    for path in (APP / "releases", CONFIG / "enrollment", UPDATE_STATUS):
        if path.exists():
            shutil.rmtree(path)
    if purge_data:
        for path in (DATA, HOTSPOT_DATA, KIOSK_HOME):
            if path.exists():
                shutil.rmtree(path)
        ENV_FILE.unlink(missing_ok=True)
    print("PiCarousel désinstallé. Les sauvegardes sont conservées dans /var/backups/picarousel.")


def diagnostic_commands(commands) -> None:
    for label, command in commands:
        print(f"\n{label}", flush=True)
        try:
            run(*command, check=False, timeout=10)
        except (OSError, subprocess.SubprocessError):
            print("Commande indisponible.")


def diagnostic_wifi(interface: str) -> None:
    if not interface:
        try:
            interface = wifi_interface(None)
        except (DeploymentError, OSError, subprocess.SubprocessError):
            interface = "wlan0"
    if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}", interface) or interface.startswith("-"):
        raise DeploymentError("Nom d'interface Wi-Fi invalide.")
    print(f"Diagnostic Wi-Fi pour {interface}", flush=True)
    diagnostic_commands((
        ("Radio Wi-Fi", ("nmcli", "radio", "wifi")),
        ("Blocages matériels et logiciels", ("rfkill", "list", "wifi")),
        ("Pays et canaux autorisés", ("iw", "reg", "get")),
        ("Interface Wi-Fi et profil actif", ("nmcli", "-f", "GENERAL,WIFI-PROPERTIES,IP4",
                                          "device", "show", interface)),
        ("Mode et canal radio", ("iw", "dev", interface, "info")),
        ("Appareils associés", ("iw", "dev", interface, "station", "dump")),
        ("Serveurs DHCP IPv4 à l’écoute", ("ss", "-4ulpn", "sport = :67")),
        ("Voisins IPv4 connus", ("ip", "-4", "neigh", "show", "dev", interface)),
        ("Journaux Wi-Fi et DHCP des cinq dernières minutes", (
            "journalctl", "-b", "--no-pager", "--since=-5min", "-n", "150", "-u", "NetworkManager.service",
            "-u", "wpa_supplicant.service", "-u", "iwd.service", "-u", "picarousel-hotspot-*.service",
        )),
    ))
    try:
        health_response = request("/api/v1/health", base="http://192.168.4.1")
        print(f"\nAPI via Nginx à 192.168.4.1 : {health_response.decode()}")
    except (OSError, ValueError, DeploymentError):
        print("\nContrôle de santé de l’API en échec à 192.168.4.1.")


def diagnostic() -> None:
    diagnostic_commands((
        ("Système", ("uname", "-a")),
        ("Architecture", ("dpkg", "--print-architecture")),
        ("Services", ("systemctl", "--no-pager", "status", API, SOCKET, RECOVERY, WATCH, "nginx", "display-manager")),
        ("Session graphique", ("loginctl", "list-sessions", "--no-legend")),
        ("Interfaces NetworkManager", ("nmcli", "device", "status")),
        ("Réseau IPv4", ("ip", "-4", "address", "show")),
        ("Espace disque", ("df", "-h", "/var/lib")),
        ("Configuration Nginx", ("nginx", "-t")),
        ("Journaux PiCarousel", ("journalctl", "--no-pager", "-n", "25", "-u", API, "-u", RECOVERY)),
    ))
    try:
        health_response = request("/api/v1/health")
        print(f"API via Nginx : {health_response.decode()}")
    except (OSError, ValueError, DeploymentError):
        print("Contrôle de santé de l’API en échec via Nginx.")
    try:
        status = json.loads(request("/api/v1/settings/diagnostic"))
        print(json.dumps(status, ensure_ascii=False, indent=2))
    except (OSError, ValueError, DeploymentError):
        print("Diagnostic de l’API indisponible via Nginx.")
    try:
        check_database(DATA / "catalog.sqlite3")
        print("SQLite : intégrité vérifiée.")
    except (OSError, DeploymentError, sqlite3.Error):
        print("SQLite : base absente ou contrôle en échec.")


def package_digest(value: str) -> str:
    if not re.fullmatch(r"[a-f0-9]{64}", value):
        raise argparse.ArgumentTypeError("Empreinte de paquet invalide.")
    return value


def parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="action", required=True)
    for action in ("install", "update"):
        options = sub.add_parser(action)
        options.add_argument("--offline", type=lambda value: Path(value).resolve(), metavar="DOSSIER")
        options.add_argument("--wifi-interface", metavar="INTERFACE")
        options.add_argument("--wifi-country", metavar="CODE")
        options.add_argument("--graphics", choices=("auto", "wayland", "x11"), default="auto")
        if action == "update":
            options.add_argument("--rollback", action="store_true")
            options.add_argument("--package-digest", type=package_digest, help=argparse.SUPPRESS)
    sub.add_parser("uninstall").add_argument("--purge-data", action="store_true")
    sub.add_parser("backup").add_argument("destination", type=lambda value: Path(value).absolute(), nargs="?")
    sub.add_parser("restore").add_argument("archive", type=lambda value: Path(value).resolve())
    diagnostic_options = sub.add_parser("diagnostic")
    diagnostic_options.add_argument("--wifi", nargs="?", const="", metavar="INTERFACE")
    sub.add_parser("prepare-offline").add_argument("destination", type=lambda value: Path(value).resolve())
    return parser


def main() -> int:
    args = parser().parse_args()
    if os.geteuid() != 0:
        print("Exécutez cette commande avec sudo.", file=sys.stderr)
        return 1
    try:
        if args.action == "diagnostic":
            if args.wifi is None:
                diagnostic()
            else:
                diagnostic_wifi(args.wifi)
            return 0
        locks = Path("/run/picarousel-deploy")
        root_directory(locks, 0o700)
        with (locks / "lock").open("a") as lockfile:
            fcntl.flock(lockfile, fcntl.LOCK_EX | fcntl.LOCK_NB)
            if args.action == "update" and args.rollback:
                manual_rollback()
            elif args.action in {"install", "update"}:
                install_or_update(args, platform())
            elif args.action == "prepare-offline":
                prepare_bundle(args.destination, platform())
            elif args.action == "backup":
                backup(args.destination)
            elif args.action == "restore":
                restore(args.archive)
            elif args.action == "uninstall":
                uninstall(args.purge_data)
    except BlockingIOError:
        print("Une opération de maintenance PiCarousel est déjà en cours.", file=sys.stderr)
        return 1
    except (DeploymentError, OSError, subprocess.SubprocessError, tarfile.TarError, sqlite3.Error, ValueError) as error:
        print(f"PiCarousel : {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
