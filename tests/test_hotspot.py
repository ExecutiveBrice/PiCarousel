import importlib.util
import stat
from pathlib import Path
from types import SimpleNamespace
from uuid import uuid4

import pytest

from picarousel.administration import LocalSystem


ENTRY = Path(__file__).resolve().parents[1] / "deploy/network/picarousel_hotspot.py"
spec = importlib.util.spec_from_file_location("picarousel_hotspot", ENTRY)
helper = importlib.util.module_from_spec(spec)
spec.loader.exec_module(helper)


class NM:
    def __init__(self):
        self.commands = []
        self.remaining_failures = 0
        self.loaded = None
        self.managed = None
        self.legacy = str(uuid4())
        self.eth = str(uuid4())
        self.active = self.legacy
        self.ap_supported = True
        self.ip_ok = True
        self.fail_schedule = False
        self.require_loaded = False

    def execute(self, *args, timeout=8):
        self.commands.append(args)
        if args[0] == helper.SYSTEMD_RUN:
            if self.fail_schedule:
                raise helper.HotspotError("Planification impossible.")
            return ""
        if "GENERAL.TYPE" in args:
            return "wifi"
        if "WIFI-PROPERTIES.AP" in args:
            return "yes" if self.ap_supported else "no"
        if "--active" in args:
            return f"{self.eth}:eth0\n{self.active}:wlan0" if self.active else f"{self.eth}:eth0"
        if "IP4.ADDRESS" in args:
            return helper.ADDRESS if self.ip_ok else "192.168.9.3/24"
        if "load" in args:
            self.loaded = Path(args[-1]).read_text()
            self.managed = next(line[5:] for line in self.loaded.splitlines() if line.startswith("uuid="))
            return ""
        if "reload" in args:
            return ""
        if "delete" in args:
            if self.active == args[-1]:
                self.active = None
            self.managed = None
            return ""
        if "down" in args:
            self.active = None
            return ""
        if "up" in args:
            if self.remaining_failures:
                self.remaining_failures -= 1
                raise helper.HotspotError("Activation refusée.")
            identifier = args[args.index("uuid") + 1]
            if self.require_loaded and self.managed != identifier:
                raise helper.HotspotError("Profil absent de NetworkManager.")
            self.active = identifier
            return ""
        if args[1:3] == ("-g", "UUID"):
            return "\n".join(filter(None, (self.legacy, self.managed, self.eth)))
        raise AssertionError(args)


@pytest.fixture
def network(tmp_path, monkeypatch):
    sim = NM()
    monkeypatch.setattr(helper, "run", sim.execute)
    state = tmp_path / "state"
    state.mkdir()
    hotspot = helper.Hotspot(state, tmp_path / "hotspot.nmconnection")
    return hotspot, sim


def test_install_defaults_random_psk_and_ethernet(network):
    hotspot, sim = network
    hotspot.install("wlan0")
    status = hotspot.status()
    settings = hotspot.status(reveal=True)
    assert status["active"] and status["interface"] == "wlan0" and status["ssid"] == "PiCarousel"
    assert status["address"] == "192.168.4.1" and "password" not in status
    password = settings["password"]
    assert len(password) == 32
    assert not any(password in arg for command in sim.commands for arg in command)
    assert stat.S_IMODE(hotspot.profile.stat().st_mode) == 0o600
    for line in ["mode=ap", "band=bg", "channel=6", "autoconnect=true", "method=shared",
                 "address1=192.168.4.1/24", "may-fail=false", "never-default=true", "key-mgmt=wpa-psk",
                 "proto=rsn;", "pairwise=ccmp;", "group=ccmp;", "pmf=1", "wps-method=1", f"psk={password}"]:
        assert line in sim.loaded.splitlines()
    hotspot.install("wlan0")
    assert hotspot.status(reveal=True)["password"] == password
    assert not any(sim.eth in command or "eth0" in command for command in sim.commands)


@pytest.mark.parametrize("recovery", ["uplink-stop", "boot", "deadline", "association_failure"])
def test_temporary_internet_preserves_confirmed_hotspot(network, recovery):
    hotspot, sim = network
    hotspot.install("wlan0")
    confirmed = hotspot.active.read_bytes()
    hotspot.configure_uplink("Box", "secret\\ internet")
    assert stat.S_IMODE(hotspot.uplink_credentials.stat().st_mode) == 0o600

    if recovery == "association_failure":
        sim.remaining_failures = 1
        with pytest.raises(helper.HotspotError):
            hotspot.start_uplink()
        hotspot.stop_uplink()
    else:
        hotspot.start_uplink()
        assert stat.S_IMODE(hotspot.uplink_profile.stat().st_mode) == 0o600
        assert "autoconnect=false" in hotspot.uplink_profile.read_text()
        hotspot.ensure()
        assert not hotspot.status()["active"]
        if recovery == "deadline":
            session = helper.load(hotspot.uplink)
            hotspot.record(hotspot.uplink, {**session, "monotonic_deadline": 0})
            hotspot.ensure()
        elif recovery == "boot":
            hotspot.recover()
        else:
            hotspot.stop_uplink()

    assert hotspot.status()["active"]
    assert hotspot.active.read_bytes() == confirmed
    assert not hotspot.uplink.exists()
    assert not hotspot.uplink_profile.exists()
    assert not any("secret" in arg for command in sim.commands for arg in command)


def test_install_replaces_the_legacy_default_password_once(network):
    hotspot, _ = network
    hotspot.install("wlan0")
    token = hotspot.configure("Écran", "picarousel")["trial_id"]
    hotspot.apply(token)
    hotspot.confirm(token)
    before = helper.load(hotspot.active)

    hotspot.install("wlan0")
    password = hotspot.status(reveal=True)["password"]
    assert len(password) == 32
    assert helper.load(hotspot.active) == {**before, "password": password}
    hotspot.install("wlan0")
    assert hotspot.status(reveal=True)["password"] == password


def test_console_reset_changes_existing_password_only(network):
    hotspot, sim = network
    hotspot.install("wlan0")
    token = hotspot.configure("Écran", "ancien-mot-de-passe")["trial_id"]
    hotspot.apply(token)
    hotspot.confirm(token)
    before = helper.load(hotspot.active)

    hotspot.install("wlan0")
    assert helper.load(hotspot.active) == before
    hotspot.reset_password()
    password = hotspot.status(reveal=True)["password"]
    assert len(password) == 32
    assert helper.load(hotspot.active) == {**before, "password": password}
    assert hotspot.status()["active"] and f"psk={password}" in sim.loaded.splitlines()
    assert not hotspot.trial.exists()

    hotspot.reset_password()
    assert hotspot.status(reveal=True)["password"] != password


def test_console_reset_restores_existing_password_on_activation_failure(network):
    hotspot, sim = network
    hotspot.install("wlan0")
    token = hotspot.configure("Écran", "ancien-mot-de-passe")["trial_id"]
    hotspot.apply(token)
    hotspot.confirm(token)
    before = helper.load(hotspot.active)

    sim.remaining_failures = 1
    with pytest.raises(helper.HotspotError, match="Activation du point d’accès sur wlan0 en échec"):
        hotspot.reset_password()

    assert helper.load(hotspot.active) == before
    assert hotspot.status()["active"] and "psk=ancien-mot-de-passe" in sim.loaded.splitlines()
    assert not hotspot.trial.exists()


def test_install_refuses_unsupported_wifi_and_restores_legacy_on_failure(network):
    hotspot, sim = network
    sim.ap_supported = False
    with pytest.raises(helper.HotspotError, match="mode point d’accès"):
        hotspot.install("wlan0")
    assert not hotspot.profile.exists()
    sim.ap_supported = True
    sim.remaining_failures = 1
    with pytest.raises(helper.HotspotError, match="Activation du point d’accès sur wlan0 en échec"):
        hotspot.install("wlan0")
    assert sim.active == sim.legacy
    assert not hotspot.profile.exists() and not hotspot.trial.exists()


def test_set_clock_allows_only_a_valid_epoch(network, monkeypatch):
    hotspot, _ = network
    commands = []
    monkeypatch.setattr(helper, "run", lambda *args: commands.append(args))
    for rejected in (False, "2026-01-01", 0, 4102444800):
        with pytest.raises(helper.HotspotError):
            hotspot.dispatch({"operation": "set-clock", "epoch": rejected})
    assert not commands
    epoch = 1767225600
    assert hotspot.dispatch({"operation": "set-clock", "epoch": epoch}) == {"epoch": epoch}
    assert commands == [
        ("/usr/bin/timedatectl", "set-ntp", "false"),
        ("/usr/bin/timedatectl", "set-time", f"@{epoch}"),
    ]


def test_trial_confirm_then_timer_is_stale(network):
    hotspot, sim = network
    hotspot.install("wlan0")
    old = hotspot.profile.read_text()
    queued = hotspot.configure("Écran; public", 'Clef \\ locale;')
    token = queued["trial_id"]
    assert queued["phase"] == "queued" and hotspot.profile.read_text() == old
    assert any("--on-active=3s" in command for command in sim.commands)
    hotspot.apply(token)
    assert hotspot.status()["phase"] == "trial"
    assert hotspot.status()["ssid"] == "Écran; public"
    assert hotspot.dispatch({"operation": "confirmed-credentials"})["ssid"] == "PiCarousel"
    assert any("--on-active=180s" in command for command in sim.commands)
    assert "psk=Clef\\s\\\\\\slocale;" in sim.loaded
    assert not any("Clef" in arg for command in sim.commands for arg in command)
    with pytest.raises(helper.HotspotError):
        hotspot.confirm("incorrect")
    confirmed = hotspot.confirm(token)
    assert confirmed["active"] and confirmed["phase"] is None
    assert hotspot.dispatch({"operation": "confirmed-credentials"}) == {"ssid": "Écran; public", "password": 'Clef \\ locale;'}
    hotspot.expire(token)
    hotspot.recover()
    assert hotspot.status()["ssid"] == "Écran; public"


@pytest.mark.parametrize("event", ["failed_up", "expired", "reboot"])
def test_failed_or_unconfirmed_trial_restores_password(network, event):
    hotspot, sim = network
    hotspot.install("wlan0")
    old = hotspot.status(reveal=True)["password"]
    queued = hotspot.configure("Nouveau", "secret-nouveau")
    token = queued["trial_id"]
    if event == "failed_up":
        sim.remaining_failures = 1
        with pytest.raises(helper.HotspotError):
            hotspot.apply(token)
    else:
        hotspot.apply(token)
        (hotspot.recover if event == "reboot" else lambda: hotspot.expire(token))()
    status = hotspot.status(reveal=True)
    assert status["active"] and status["phase"] == "rolled_back"
    assert status["ssid"] == "PiCarousel" and status["password"] == old
    assert not hotspot.trial.exists()


def test_timer_failure_and_invalid_privileged_requests_leave_network_unchanged(network):
    hotspot, sim = network
    hotspot.install("wlan0")
    sim.fail_schedule = True
    old = hotspot.profile.read_text()
    with pytest.raises(helper.HotspotError):
        hotspot.configure("Nouveau", "password")
    assert not hotspot.trial.exists()
    assert hotspot.profile.read_text() == old
    for payload in [
        {"operation": "configure", "ssid": "a\n[connection]", "password": "password"},
        {"operation": "configure", "ssid": "new", "password": 1234},
        {"operation": "configure", "ssid": "new", "password": "password", "interface": "eth0"},
        {"operation": "install"},
    ]:
        with pytest.raises(helper.HotspotError):
            hotspot.dispatch(payload)


def test_settings_qr_is_available_without_credentials(client, monkeypatch):
    payloads = []
    monkeypatch.setattr(LocalSystem, "hotspot_exchange", staticmethod(
        lambda operation: {"ssid": "Pi;Test", "password": 'Secret:Test"'}
    ))

    def qr(command, *, input, **options):
        assert command[0] == "qrencode" and "Secret" not in repr(command)
        payloads.append(input)
        return SimpleNamespace(stdout=b"\x89PNG")

    monkeypatch.setattr("picarousel.administration.subprocess.run", qr)
    for kind in ("wifi", "admin"):
        url = f"/api/v1/settings/hotspot/qr/{kind}"
        result = client.get(url)
        assert result.status_code == 200
        assert result.headers["content-type"] == "image/png"
        assert result.headers["cache-control"] == "no-store"
    wifi = b'WIFI:T:WPA;S:Pi\\;Test;P:Secret\\:Test\\";;'
    assert payloads == [wifi, b"http://192.168.4.1/"]


def test_trial_cannot_be_confirmed_after_deadline(network, monkeypatch):
    hotspot, _ = network
    now = [1000]
    monkeypatch.setattr(helper.time, "monotonic", lambda: now[0])
    hotspot.install("wlan0")
    token = hotspot.configure("Essai", "secret-nouveau")["trial_id"]
    hotspot.apply(token)
    now[0] += helper.TRIAL_SECONDS
    with pytest.raises(helper.HotspotError, match="expiré"):
        hotspot.confirm(token)
    assert hotspot.status()["ssid"] == "PiCarousel"


def test_watchdog_clears_a_queued_trial_when_its_timer_was_lost(network, monkeypatch):
    hotspot, sim = network
    now = [1]
    monkeypatch.setattr(helper.time, "monotonic", lambda: now[0])
    hotspot.install("wlan0")
    hotspot.configure("Essai", "secret-nouveau")
    sim.commands.clear()
    now[0] += 60
    hotspot.ensure()
    assert hotspot.status()["phase"] == "rolled_back"
    assert not hotspot.trial.exists()
    assert not any("down" in command or "up" in command for command in sim.commands)


def test_failed_expiration_timer_prevents_candidate_activation(network):
    hotspot, sim = network
    hotspot.install("wlan0")
    queued = hotspot.configure("Nouveau", "secret-nouveau")
    sim.fail_schedule = True
    with pytest.raises(helper.HotspotError, match="Planification impossible"):
        hotspot.apply(queued["trial_id"])
    assert "secret-nouveau" not in hotspot.profile.read_text()
    assert hotspot.status()["ssid"] == "PiCarousel"


def test_hotspot_watch_restarts_existing_profile_without_rewriting_file(network):
    hotspot, sim = network
    hotspot.install("wlan0")
    previous = hotspot.profile.stat().st_mtime_ns
    sim.active = None
    sim.managed = None
    sim.require_loaded = True
    hotspot.ensure()
    assert hotspot.status()["active"]
    assert hotspot.profile.stat().st_mtime_ns == previous
    trial = hotspot.configure("Essai", "new-password")
    sim.active = None
    hotspot.ensure()
    assert not hotspot.status()["active"] and trial["phase"] == "queued"


@pytest.mark.parametrize("reconcile", ["install", "ensure"])
def test_reconcile_repairs_an_active_profile_with_stale_credentials(network, reconcile):
    hotspot, sim = network
    hotspot.install("wlan0")
    confirmed = helper.load(hotspot.active)
    drift = helper.keyfile({**confirmed, "password": "stale-password"})
    hotspot.profile.write_bytes(drift.encode("utf-8"))
    sim.loaded = drift
    assert hotspot.status()["active"]

    if reconcile == "install":
        hotspot.install("wlan0")
    else:
        hotspot.ensure()

    assert hotspot.status()["active"] and helper.load(hotspot.active) == confirmed
    assert sim.loaded == helper.keyfile(confirmed)
    sim.commands.clear()
    hotspot.ensure()
    assert not any("down" in command or "up" in command for command in sim.commands)


@pytest.mark.parametrize("setting", ["channel=6", "wps-method=1", "pmf=1", "pairwise=ccmp;", "group=ccmp;"])
def test_install_applies_new_profile_settings_without_changing_credentials(network, setting):
    hotspot, sim = network
    hotspot.install("wlan0")
    confirmed = helper.load(hotspot.active)
    previous_profile = helper.keyfile(confirmed).replace(setting + "\n", "")
    hotspot.profile.write_bytes(previous_profile.encode("utf-8"))
    sim.loaded = previous_profile
    sim.commands.clear()

    hotspot.install("wlan0")

    assert setting in sim.loaded.splitlines()
    assert helper.load(hotspot.active) == confirmed
    assert any("down" in command for command in sim.commands)
    assert any("up" in command for command in sim.commands)


def test_watchdog_recovers_an_interrupted_console_reset(network):
    hotspot, _ = network
    hotspot.install("wlan0")
    confirmed = helper.load(hotspot.active)
    candidate = {**confirmed, "password": "interrupted-reset"}
    hotspot.record(hotspot.trial, {"candidate": candidate, "previous": None})
    hotspot.activate(candidate)

    hotspot.ensure()

    assert not hotspot.trial.exists()
    assert hotspot.status()["phase"] == "rolled_back"
    assert hotspot.profile.read_bytes() == helper.keyfile(confirmed).encode("utf-8")


def test_console_repair_restarts_a_matching_profile_without_changing_credentials(network):
    hotspot, sim = network
    hotspot.install("wlan0")
    confirmed = helper.load(hotspot.active)
    sim.commands.clear()

    hotspot.repair()

    assert helper.load(hotspot.active) == confirmed
    assert any("down" in command for command in sim.commands)
    assert any("up" in command for command in sim.commands)
    with pytest.raises(helper.HotspotError):
        hotspot.dispatch({"operation": "repair"})
