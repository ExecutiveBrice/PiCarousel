import io
import sqlite3
import sys
import tarfile
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest


SCRIPT_DIR = Path(__file__).resolve().parents[1] / "scripts"
sys.path.insert(0, str(SCRIPT_DIR))
import deployment_data  # noqa: E402
import manage  # noqa: E402
sys.path.remove(str(SCRIPT_DIR))


def catalog(path: Path, label="original") -> None:
    path.mkdir(parents=True, exist_ok=True)
    (path / "media").mkdir(exist_ok=True)
    (path / "thumbnails").mkdir(exist_ok=True)
    (path / "media" / "1.png").write_text(label)
    (path / "thumbnails" / "1.jpg").write_text("miniature")
    with closing(sqlite3.connect(path / "catalog.sqlite3")) as connection, connection:
        connection.execute("PRAGMA user_version=4")
        connection.execute("CREATE TABLE sample (name TEXT)")
        connection.execute("INSERT INTO sample VALUES (?)", (label,))


def label(path):
    with closing(sqlite3.connect(path / "catalog.sqlite3")) as connection:
        return connection.execute("SELECT name FROM sample").fetchone()[0]


def test_installer_checks_kiosk_route_and_fallback_manifest(monkeypatch):
    responses = {"/player": b'<script src="/assets/player.js"></script>',
                 "/api/v1/kiosk/fallback": b'{"queue":[]}'}
    monkeypatch.setattr(manage, "request", responses.__getitem__)
    manage.verify_kiosk()
    responses["/api/v1/kiosk/fallback"] = b"invalid"
    with pytest.raises(manage.DeploymentError, match="manifeste"):
        manage.verify_kiosk()


def test_wifi_diagnostic_checks_association_dhcp_and_http_without_reading_secrets(monkeypatch, capsys):
    commands = []

    def run(*command, **kwargs):
        commands.append(command)
        if command[0] == "iw":
            raise FileNotFoundError

    def request(path, *, base):
        assert path == "/api/v1/health" and base == "http://192.168.4.1"
        return b'{"status":"ok"}'

    monkeypatch.setattr(manage, "run", run)
    monkeypatch.setattr(manage, "request", request)
    monkeypatch.setattr(manage, "wifi_interface", lambda requested: "wlan1")
    manage.diagnostic_wifi("")
    assert ("iw", "dev", "wlan1", "station", "dump") in commands
    assert ("ss", "-4ulpn", "sport = :67") in commands
    assert any("NetworkManager.service" in command for command in commands)
    assert all("--show-secrets" not in command and "credentials" not in command for command in commands)
    assert 'API via Nginx à 192.168.4.1 : {"status":"ok"}' in capsys.readouterr().out


def test_coherent_backup_and_restore_retains_previous_tree(tmp_path):
    original = tmp_path / "picarousel"
    catalog(original)
    (original / ".staging").mkdir()
    (original / ".staging" / "temporary").write_text("incomplete")
    (original / ".picarousel-interrompu").write_text("manifeste incomplet")
    archive = tmp_path / "backup.tar.gz"
    deployment_data.backup_data(original, archive)
    assert archive.stat().st_mode & 0o777 == 0o600
    with pytest.raises(FileExistsError):
        deployment_data.backup_data(original, archive)

    current = tmp_path / "current"
    catalog(current, "recent")
    previous = tmp_path / "previous"
    deployment_data.restore_data(current, archive, lambda _: None, lambda: None, previous)
    assert label(current) == "original" and label(previous) == "recent"
    assert (current / "media" / "1.png").read_text() == "original"
    assert (current / "thumbnails" / "1.jpg").read_text() == "miniature"
    assert not (current / ".staging").exists()
    assert not (current / ".picarousel-interrompu").exists()


@pytest.mark.parametrize("filename,kind", [
    ("picarousel/../outside", tarfile.REGTYPE),
    ("/etc/passwd", tarfile.REGTYPE),
    ("picarousel/media/link", tarfile.SYMTYPE),
    ("picarousel/media/hardlink", tarfile.LNKTYPE),
])
def test_restore_refuses_archive_escape(tmp_path, filename, kind):
    current = tmp_path / "data"
    catalog(current)
    archive = tmp_path / "bad.tar"
    with tarfile.open(archive, "w") as stream:
        member = tarfile.TarInfo(filename)
        member.type = kind
        if kind == tarfile.REGTYPE:
            member.size = 1
        else:
            member.linkname = "/etc/passwd"
        stream.addfile(member, io.BytesIO(b"x") if member.isfile() else None)
    with pytest.raises(deployment_data.DeploymentError, match="non permise"):
        deployment_data.restore_data(current, archive, lambda _: None, lambda: None, tmp_path / "prior")
    assert label(current) == "original"
    assert not (tmp_path / "outside").exists()


def test_restore_reverts_when_new_data_cannot_start(tmp_path):
    current = tmp_path / "data"
    catalog(current)
    foreign = tmp_path / "foreign"
    catalog(foreign, "nouveau")
    archive = tmp_path / "foreign.tar.gz"
    deployment_data.backup_data(foreign, archive)
    actions = []

    def fail():
        actions.append("start")
        assert label(current) == "nouveau"
        raise RuntimeError("API indisponible")

    with pytest.raises(RuntimeError, match="indisponible"):
        deployment_data.restore_data(current, archive, lambda _: None, fail, tmp_path / "previous",
                                     deactivate=lambda: actions.append("stop"))
    assert label(current) == "original"
    assert actions == ["start", "stop"]
    failed, = tmp_path.glob(".picarousel-restore-*")
    assert label(failed) == "nouveau"


@pytest.fixture
def local_deployment(tmp_path, monkeypatch):
    for name in (
        "APP", "CONFIG", "DATA", "BACKUPS", "KIOSK_HOME", "ACTIVE", "HOTSPOT", "HOTSPOT_DATA", "HOTSPOT_DNS",
        "ENV_FILE", "STATE", "LIGHTDM", "DISPLAY_ALIAS", "SLEEP", "VHOST", "SITE_LINK", "DEFAULT_SITE",
        "SYSTEM_UNITS", "KIOSK_UNIT", "POLKIT", "NGINX_RESTART", "NM_RESTART", "UPDATE_STATUS",
    ):
        monkeypatch.setattr(manage, name, tmp_path / str(getattr(manage, name)).lstrip("/"))
    monkeypatch.setattr(manage, "DESKTOPS", tuple(tmp_path / str(path).lstrip("/") for path in manage.DESKTOPS))
    commands = []
    lightdm = tmp_path / "lightdm.service"
    lightdm.touch()

    def run(*args, **kwargs):
        commands.append(tuple(str(arg) for arg in args))
        if args[:2] == ("systemctl", "get-default"):
            return SimpleNamespace(stdout="multi-user.target", returncode=0)
        if args[:2] == ("systemctl", "show"):
            return SimpleNamespace(stdout=str(lightdm), returncode=0)
        return SimpleNamespace(stdout="", returncode=0)

    monkeypatch.setattr(manage, "run", run)
    monkeypatch.setattr(manage, "dependencies", lambda *_: None)
    monkeypatch.setattr(manage, "configure_wifi_country", lambda _: None)
    monkeypatch.setattr(manage, "wifi_interface", lambda interface: interface or "wlan0")
    monkeypatch.setattr(manage, "ensure_user", lambda *_, **__: None)
    monkeypatch.setattr(manage, "account_permissions", lambda _: None)
    monkeypatch.setattr(manage, "health", lambda: None)
    monkeypatch.setattr(manage, "verify_kiosk", lambda: None)
    monkeypatch.setattr(manage, "install_kiosk_assets", lambda _: None)
    candidate = manage.APP / "releases" / "nouveau"
    candidate.mkdir(parents=True)
    monkeypatch.setattr(manage, "release", lambda _: candidate)
    return candidate, commands


def test_update_reverts_configs_environment_and_data_on_failure(local_deployment, monkeypatch):
    candidate, commands = local_deployment
    stable = candidate.with_name("stable")
    stable.mkdir()
    manage.link(manage.ACTIVE, stable)
    manage.write(manage.VHOST, "previous nginx config")
    manage.write(manage.HOTSPOT_DNS, "previous dns config")
    manage.write(manage.ENV_FILE, "PICAROUSEL_API_KEY=ancienne\n", 0o600)
    catalog(manage.DATA)

    def fail():
        (manage.DATA / "media" / "1.png").write_text("candidate failure")
        # Le nouveau script de configuration a retiré l'ancien fichier DNS.
        manage.HOTSPOT_DNS.unlink()
        raise manage.DeploymentError("Échec du contrôle QR")

    monkeypatch.setattr(manage, "generate_enrollment", fail)
    options = manage.parser().parse_args(["update", "--graphics", "x11"])
    with pytest.raises(manage.DeploymentError, match="Échec"):
        manage.install_or_update(options, {})
    assert manage.ACTIVE.resolve() == stable
    assert manage.VHOST.read_text() == "previous nginx config"
    assert manage.HOTSPOT_DNS.read_text() == "previous dns config"
    assert (manage.DATA / "media" / "1.png").read_text() == "original"
    assert manage.ENV_FILE.read_text() == "PICAROUSEL_API_KEY=ancienne\n"
    assert not (manage.BACKUPS / "pending-update").exists()
    assert ("systemctl", "start", manage.API) in commands
    assert not (manage.SYSTEM_UNITS / "picarousel-update.service").exists()
    recovered, = manage.DATA.parent.glob("picarousel.previous-*")
    assert (recovered / "media" / "1.png").read_text() == "candidate failure"


def test_reinstall_preserves_media_without_generating_an_api_key(local_deployment, monkeypatch):
    candidate, _ = local_deployment
    monkeypatch.setattr(manage, "generate_enrollment", lambda: None)
    catalog(manage.DATA)
    options = manage.parser().parse_args(["install", "--graphics", "wayland"])
    manage.install_or_update(options, {})
    manage.install_or_update(options, {})
    assert not manage.ENV_FILE.exists()
    assert manage.ACTIVE.resolve() == candidate
    assert label(manage.DATA) == "original"
    assert "autologin-session=picarousel-wayland" in (manage.CONFIG / "lightdm.conf").read_text()
    assert "AllowSuspend=no" in manage.SLEEP.read_text()
    assert (manage.SYSTEM_UNITS / "picarousel-update.service").is_file()
    assert (manage.APP / "bin/offline-update.py").is_file()


def test_offline_manifest_matches_host_and_rejects_unlisted_package(tmp_path):
    wheel = tmp_path / "wheels" / "picarousel.whl"
    wheel.parent.mkdir()
    wheel.write_bytes(b"wheel")
    platform = {"architecture": "arm64", "release": "12"}
    manage.json_write(tmp_path / "manifest.json", {
        "platform": platform, "sha256": {"wheels/picarousel.whl": manage.hash_file(wheel)},
    })
    manage.validate_bundle(tmp_path, platform)
    with pytest.raises(manage.DeploymentError, match="correspond"):
        manage.validate_bundle(tmp_path, {"architecture": "armhf"})
    (wheel.parent / "unexpected.whl").touch()
    with pytest.raises(manage.DeploymentError, match="manifeste"):
        manage.validate_bundle(tmp_path, platform)


def test_offline_manifest_rejects_symlinked_package_directory(tmp_path):
    actual = tmp_path / "outside"
    actual.mkdir()
    bundle = tmp_path / "backup"
    bundle.mkdir()
    (bundle / "wheels").symlink_to(actual, target_is_directory=True)
    with pytest.raises(manage.DeploymentError, match="symbolique"):
        manage.validate_bundle(bundle, {"architecture": "arm64", "release": "12"})


def test_x11_session_and_wayland_lifecycle_are_installed(local_deployment):
    _, commands = local_deployment
    manage.setup_graphics("x11")
    assert "autologin-session=picarousel-x11" in (manage.CONFIG / "lightdm.conf").read_text()
    assert "/opt/picarousel/bin/kiosk-session x11" in manage.DESKTOPS[0].read_text()
    assert "labwc -C /etc/picarousel/labwc" in manage.DESKTOPS[1].read_text()
    assert "systemctl --user stop" in (manage.CONFIG / "labwc/shutdown").read_text()
    assert any(command[:2] == ("lightdm", "--show-config") for command in commands)


@pytest.mark.parametrize("purge", [False, True])
def test_uninstall_preserves_data_by_default_and_always_preserves_backups(local_deployment, monkeypatch, purge):
    candidate, _ = local_deployment
    monkeypatch.setattr(manage, "generate_enrollment", lambda: None)
    catalog(manage.DATA)
    options = manage.parser().parse_args(["install", "--graphics", "wayland"])
    manage.install_or_update(options, {})
    archive = next(manage.BACKUPS.glob("deployment-*/data.tar.gz"))
    manage.uninstall(purge)
    assert archive.is_file()
    assert manage.DATA.exists() == (not purge)
    assert not manage.ENV_FILE.exists()
    assert not candidate.exists()
    assert not manage.STATE.exists()
    assert not manage.SITE_LINK.is_symlink()


def test_backup_can_publish_to_a_volume_without_hardlinks(tmp_path, monkeypatch):
    from errno import ENOTSUP

    source = tmp_path / "source"
    catalog(source)

    def unsupported(*_):
        raise OSError(ENOTSUP, "no hardlinks")

    monkeypatch.setattr(deployment_data.os, "link", unsupported)
    archive = tmp_path / "archive.tar.gz"
    deployment_data.backup_data(source, archive)
    assert tarfile.is_tarfile(archive)
    with pytest.raises(FileExistsError):
        deployment_data.backup_data(source, archive)
