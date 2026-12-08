#!/usr/bin/python3
"""Interface privilégiée pour le seul profil NetworkManager de PiCarousel."""

import fcntl
import json
import os
import re
import secrets
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from uuid import UUID, uuid4


ADDRESS = "192.168.4.1/24"
PROFILE = "PiCarousel-hotspot"
LEGACY_DEFAULT_PASSWORD = "picarousel"
EXECUTABLE = "/usr/libexec/picarousel-hotspot"
NMCLI = "/usr/bin/nmcli"
SYSTEMD_RUN = "/usr/bin/systemd-run"
TRIAL_SECONDS = 180
APPLY_DELAY = 3
UPLINK_SECONDS = 720


class HotspotError(Exception):
    pass


def run(*command: str, timeout: int = 8) -> str:
    try:
        result = subprocess.run(command, capture_output=True, text=True, timeout=timeout, check=True,
                                env={**os.environ, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError) as error:
        raise HotspotError(f"Échec de {Path(command[0]).name}.") from error
    return result.stdout.strip()


def atomic_write(path: Path, text: str) -> None:
    handle = tempfile.NamedTemporaryFile(mode="w", dir=path.parent, encoding="utf-8", newline="\n", delete=False)
    temporary = Path(handle.name)
    try:
        with handle:
            handle.write(text)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)
    sync_directory(path.parent)


def sync_directory(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def load(path: Path) -> dict | None:
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return None


def trial_expired(trial: dict) -> bool:
    deadline = trial.get("monotonic_deadline")
    if deadline is not None:
        return time.monotonic() >= deadline
    return time.time() >= trial.get("deadline", float("inf"))


def credentials(ssid: object, password: object) -> tuple[str, str]:
    if not isinstance(ssid, str) or not ssid.isprintable() or not 1 <= len(ssid.encode()) <= 32:
        raise HotspotError("Le SSID doit contenir 1 à 32 octets imprimables.")
    if not isinstance(password, str) or not (8 <= len(password) <= 63 and password.isascii() and password.isprintable()):
        raise HotspotError("Le mot de passe doit contenir 8 à 63 caractères ASCII imprimables.")
    return ssid, password


def keyfile(config: dict, *, uplink: bool = False) -> str:
    ssid = ";".join(str(byte) for byte in config["ssid"].encode()) + ";"
    # Échappement GKeyFile. La clé Wi-Fi ne passe jamais dans les arguments d’un processus.
    password = config["password"].replace("\\", "\\\\").replace(" ", "\\s")
    if uplink:
        return f"""[connection]
id=PiCarousel-internet
uuid={config['uuid']}
type=wifi
interface-name={config['interface']}
autoconnect=false

[wifi]
mode=infrastructure
ssid={ssid}

[wifi-security]
key-mgmt=wpa-psk
psk={password}
psk-flags=0

[ipv4]
method=auto

[ipv6]
method=auto
"""
    # pmf=1 désactive le mode de transition WPA3 de wpa_supplicant.
    return f"""[connection]
id={PROFILE}
uuid={config['uuid']}
type=wifi
interface-name={config['interface']}
autoconnect=true
autoconnect-priority=999
autoconnect-retries=0

[wifi]
mode=ap
band=bg
channel=6
ssid={ssid}

[wifi-security]
key-mgmt=wpa-psk
proto=rsn;
pairwise=ccmp;
group=ccmp;
pmf=1
wps-method=1
psk={password}
psk-flags=0

[ipv4]
method=shared
address1={ADDRESS}
may-fail=false
never-default=true

[ipv6]
method=disabled
"""


class Hotspot:
    def __init__(
        self, state: Path = Path("/var/lib/picarousel-hotspot"),
        profile: Path = Path("/etc/NetworkManager/system-connections/picarousel-hotspot.nmconnection"),
    ) -> None:
        self.state = state
        self.profile = profile
        self.active = state / "active.json"
        self.trial = state / "trial.json"
        self.outcome = state / "outcome.json"
        self.uplink_credentials = state / "internet.json"
        self.uplink = state / "internet-session.json"
        self.uplink_profile = profile.with_name("picarousel-internet.nmconnection")

    def configure_uplink(self, ssid: object, password: object) -> dict:
        name, secret = credentials(ssid, password)
        if load(self.uplink):
            raise HotspotError("Une connexion Internet temporaire est déjà active.")
        if not load(self.active):
            raise HotspotError("Le point d’accès doit d’abord être installé sur le Raspberry Pi.")
        self.record(self.uplink_credentials, {"ssid": name, "password": secret})
        return {}

    def start_uplink(self) -> None:
        saved = load(self.uplink_credentials)
        confirmed = load(self.active)
        if not saved or not confirmed:
            raise HotspotError("Configurez le Wi-Fi Internet dans les paramètres de mise à jour.")
        if load(self.trial) or load(self.uplink):
            raise HotspotError("Une opération Wi-Fi est déjà en cours.")
        if self.uplink_profile.exists():
            raise HotspotError("Le fichier NetworkManager réservé à la mise à jour existe déjà.")
        config = {**saved, "uuid": str(uuid4()), "interface": confirmed["interface"]}
        self.record(self.uplink, {"uuid": config["uuid"], "monotonic_deadline": time.monotonic() + UPLINK_SECONDS})
        atomic_write(self.uplink_profile, keyfile(config, uplink=True))
        run(NMCLI, "connection", "load", str(self.uplink_profile))
        run(NMCLI, "--wait", "35", "connection", "up", "uuid", config["uuid"],
            "ifname", config["interface"], timeout=40)

    def stop_uplink(self) -> None:
        session = load(self.uplink)
        if not session:
            return
        self.record(self.uplink, {**session, "monotonic_deadline": 0})
        identifier = str(UUID(session["uuid"]))
        if identifier in run(NMCLI, "-g", "UUID", "connection", "show").splitlines():
            run(NMCLI, "connection", "delete", "uuid", identifier)
        self.uplink_profile.unlink(missing_ok=True)
        sync_directory(self.uplink_profile.parent)
        self.reconcile(load(self.active))
        self.uplink.unlink()
        sync_directory(self.state)

    def record(self, path: Path, value: dict) -> None:
        atomic_write(path, json.dumps(value, ensure_ascii=False))

    def remove_trial(self) -> None:
        self.trial.unlink(missing_ok=True)
        sync_directory(self.state)

    def active_uuid(self, interface: str) -> str | None:
        result = run(NMCLI, "-t", "--escape", "no", "-f", "UUID,DEVICE", "connection", "show", "--active")
        for line in result.splitlines():
            identifier, _, device = line.partition(":")
            if device == interface:
                return str(UUID(identifier))
        return None

    def online(self, config: dict) -> bool:
        interface = config["interface"]
        return self.active_uuid(interface) == config["uuid"] and ADDRESS in run(
            NMCLI, "-g", "IP4.ADDRESS", "device", "show", interface
        ).splitlines()

    def activate(self, config: dict) -> None:
        atomic_write(self.profile, keyfile(config))
        self.bring_up(config)

    def bring_up(self, config: dict) -> None:
        interface = config["interface"]
        identifier = config["uuid"]
        run(NMCLI, "connection", "load", str(self.profile))
        if self.active_uuid(interface) == identifier:
            run(NMCLI, "--wait", "5", "connection", "down", "uuid", identifier)
        try:
            run(NMCLI, "--wait", "20", "connection", "up", "uuid", identifier,
                "ifname", interface, timeout=24)
        except HotspotError as error:
            raise HotspotError(
                f"Activation du point d’accès sur {interface} en échec. Consultez le journal NetworkManager."
            ) from error
        if not self.online(config):
            raise HotspotError("Le point d’accès n’a pas obtenu l’adresse attendue.")

    def reconcile(self, config: dict) -> None:
        try:
            current = self.profile.read_bytes()
        except FileNotFoundError:
            current = b""
        if current != keyfile(config).encode("utf-8"):
            self.activate(config)
        elif not self.online(config):
            self.bring_up(config)

    def restore(self, trial: dict) -> None:
        before = load(self.active)
        candidate = trial["candidate"]
        if before == candidate:
            # La confirmation était déjà durable au moment de l’interruption.
            self.record(self.outcome, {"phase": None})
            self.remove_trial()
            return
        if before is not None:
            if trial.get("phase") != "queued" or not self.online(before):
                self.activate(before)
        else:
            uuids = run(NMCLI, "-g", "UUID", "connection", "show").splitlines()
            if candidate["uuid"] in uuids:
                run(NMCLI, "connection", "delete", "uuid", candidate["uuid"])
            self.profile.unlink(missing_ok=True)
            sync_directory(self.profile.parent)
            run(NMCLI, "connection", "reload")
            if trial.get("previous"):
                run(NMCLI, "--wait", "20", "connection", "up", "uuid", trial["previous"], timeout=24)
        self.record(self.outcome, {"phase": "rolled_back"})
        self.remove_trial()

    def commit(self, candidate: dict) -> None:
        self.record(self.active, candidate)
        self.record(self.outcome, {"phase": None})
        self.remove_trial()

    def activate_confirmed(self, candidate: dict, previous: str | None = None) -> None:
        trial = {"candidate": candidate, "previous": previous}
        self.record(self.trial, trial)
        try:
            self.activate(candidate)
        except (HotspotError, OSError):
            self.restore(trial)
            raise
        self.commit(candidate)

    def install(self, interface: str) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{1,15}", interface) or interface.startswith("-"):
            raise HotspotError("Nom d’interface invalide.")
        if load(self.trial):
            self.recover()
        existing = load(self.active)
        if existing:
            if existing["interface"] != interface:
                raise HotspotError("Le point d’accès est déjà associé à une autre interface.")
            if existing["password"] == LEGACY_DEFAULT_PASSWORD:
                self.rotate_password(existing)
            else:
                self.reconcile(existing)
            return
        if self.profile.exists():
            raise HotspotError("Le fichier NetworkManager réservé à PiCarousel existe déjà.")
        if run(NMCLI, "-g", "GENERAL.TYPE", "device", "show", interface) != "wifi" or run(
            NMCLI, "-g", "WIFI-PROPERTIES.AP", "device", "show", interface
        ) != "yes":
            raise HotspotError("Cette interface Wi-Fi ne prend pas en charge le mode point d’accès.")
        candidate = {"uuid": str(uuid4()), "interface": interface, "ssid": "PiCarousel",
                     "password": secrets.token_urlsafe(24)}
        self.activate_confirmed(candidate, previous=self.active_uuid(interface))

    def rotate_password(self, existing: dict) -> None:
        self.activate_confirmed({**existing, "password": secrets.token_urlsafe(24)})

    def reset_password(self) -> None:
        self.recover()
        existing = load(self.active)
        if not existing:
            raise HotspotError("Le point d’accès doit d’abord être installé sur le Raspberry Pi.")
        self.rotate_password(existing)

    def repair(self) -> None:
        self.recover()
        existing = load(self.active)
        if not existing:
            raise HotspotError("Le point d’accès doit d’abord être installé sur le Raspberry Pi.")
        self.activate(existing)

    def ensure(self) -> None:
        uplink = load(self.uplink)
        if uplink:
            if trial_expired(uplink):
                self.stop_uplink()
            return
        trial = load(self.trial)
        if trial:
            # Une installation ou un reset interrompu n’a ni identifiant ni minuterie.
            if not trial.get("id") or trial_expired(trial):
                self.restore(trial)
            else:
                return
        profile = load(self.active)
        if profile:
            self.reconcile(profile)

    def uninstall(self) -> None:
        self.recover()
        config = load(self.active)
        if not config:
            return
        uuids = run(NMCLI, "-g", "UUID", "connection", "show").splitlines()
        if config["uuid"] in uuids:
            run(NMCLI, "connection", "delete", "uuid", config["uuid"])
        self.profile.unlink(missing_ok=True)
        sync_directory(self.profile.parent)

    def schedule(self, operation: str, token: str, delay: int) -> None:
        run(SYSTEMD_RUN, "--quiet", "--collect", f"--unit=picarousel-hotspot-{operation}-{token}",
            f"--on-active={delay}s", "--timer-property=AccuracySec=1s",
            "--property=ProtectSystem=strict", "--property=NoNewPrivileges=yes",
            "--property=ProtectHome=yes", "--property=UMask=0077",
            "--property=ReadWritePaths=/etc/NetworkManager/system-connections /var/lib/picarousel-hotspot",
            EXECUTABLE, operation, token)

    def configure(self, ssid: object, password: object) -> dict:
        if load(self.uplink):
            raise HotspotError("Une connexion Internet temporaire est déjà active.")
        if load(self.trial):
            raise HotspotError("Une modification Wi-Fi attend déjà sa confirmation.")
        before = load(self.active)
        if not before:
            raise HotspotError("Le point d’accès doit d’abord être installé sur le Raspberry Pi.")
        name, secret = credentials(ssid, before["password"] if password is None else password)
        candidate = {**before, "ssid": name, "password": secret}
        if before == candidate:
            return self.status()
        token = secrets.token_hex(8)
        trial = {"id": token, "candidate": candidate, "phase": "queued",
                 "monotonic_deadline": time.monotonic() + 30}
        self.record(self.trial, trial)
        try:
            self.schedule("apply", token, APPLY_DELAY)
        except HotspotError:
            self.remove_trial()
            raise
        return self.status()

    def apply(self, token: str) -> None:
        trial = load(self.trial)
        if not trial or trial.get("id") != token or trial.get("phase") != "queued":
            return
        try:
            self.schedule("expire", token, TRIAL_SECONDS)
            trial.update(phase="trial", deadline=int(time.time()) + TRIAL_SECONDS,
                         monotonic_deadline=time.monotonic() + TRIAL_SECONDS)
            self.record(self.trial, trial)
            self.activate(trial["candidate"])
        except (HotspotError, OSError):
            self.restore(trial)
            raise

    def expire(self, token: str) -> None:
        trial = load(self.trial)
        if trial and trial.get("id") == token:
            self.restore(trial)

    def recover(self) -> None:
        self.stop_uplink()
        trial = load(self.trial)
        if trial:
            self.restore(trial)

    def confirm(self, token: object) -> dict:
        trial = load(self.trial)
        if not trial or token != trial.get("id") or trial.get("phase") != "trial":
            raise HotspotError("Aucun essai Wi-Fi correspondant ne peut être confirmé.")
        if trial_expired(trial):
            self.restore(trial)
            raise HotspotError("Le délai de confirmation du Wi-Fi a expiré.")
        candidate = trial["candidate"]
        if not self.online(candidate):
            raise HotspotError("Le nouveau point d’accès n’est pas actif.")
        self.commit(candidate)
        return self.status()

    def status(self, *, reveal: bool = False) -> dict:
        trial = load(self.trial)
        live = trial["candidate"] if trial and trial.get("phase") == "trial" else load(self.active)
        phase = trial.get("phase") if trial else (load(self.outcome) or {}).get("phase")
        active = False
        if live:
            try:
                active = self.online(live)
            except HotspotError:
                pass
        status = {
            "profile": PROFILE,
            "ssid": live["ssid"] if live else None,
            "interface": live["interface"] if live else None,
            "address": ADDRESS.split("/")[0],
            "active": active,
            "manageable": live is not None,
            "phase": phase,
            "pending_ssid": trial["candidate"]["ssid"] if trial and trial.get("phase") == "queued" else None,
            "trial_id": trial.get("id") if trial else None,
            "deadline": trial.get("deadline") if trial else None,
        }
        if reveal and live:
            status["password"] = live["password"]
        return status

    def dispatch(self, request: object) -> dict:
        if not isinstance(request, dict):
            raise HotspotError("Requête invalide.")
        operation = request.get("operation")
        if operation in ("status", "credentials") and request.keys() == {"operation"}:
            return self.status(reveal=operation == "credentials")
        if operation == "confirmed-credentials" and request.keys() == {"operation"}:
            confirmed = load(self.active)
            return {field: confirmed[field] for field in ("ssid", "password")} if confirmed else {}
        if operation == "configure" and request.keys() == {"operation", "ssid", "password"}:
            return self.configure(request["ssid"], request["password"])
        if operation == "confirm" and request.keys() == {"operation", "trial_id"}:
            return self.confirm(request["trial_id"])
        if operation == "configure-uplink" and request.keys() == {"operation", "ssid", "password"}:
            return self.configure_uplink(request["ssid"], request["password"])
        if operation == "set-clock" and request.keys() == {"operation", "epoch"}:
            epoch = request["epoch"]
            if type(epoch) is not int or not 1704067200 <= epoch < 4102444800:
                raise HotspotError("Date hors des limites autorisées.")
            run("/usr/bin/timedatectl", "set-ntp", "false")
            run("/usr/bin/timedatectl", "set-time", f"@{epoch}")
            return {"epoch": epoch}
        raise HotspotError("Opération locale inconnue.")


def main(argv: list[str]) -> int:
    if os.geteuid() != 0:
        print("Ce service doit être exécuté par systemd ou administré depuis la console root.", file=sys.stderr)
        return 1
    hotspot = Hotspot()
    hotspot.state.mkdir(mode=0o700, parents=True, exist_ok=True)
    try:
        request = None
        if argv == ["serve"]:
            line = sys.stdin.buffer.readline(4097)
            if len(line) > 4096 or not line.endswith(b"\n"):
                raise HotspotError("Requête Wi-Fi trop volumineuse ou incomplète.")
            request = json.loads(line)
        with (hotspot.state / "lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | (fcntl.LOCK_NB if argv == ["serve"] else 0))
            if argv == ["serve"]:
                print(json.dumps({"result": hotspot.dispatch(request)}))
            elif argv == ["recover"]:
                hotspot.recover()
            elif argv == ["ensure"]:
                hotspot.ensure()
            elif argv == ["uplink-start"]:
                hotspot.start_uplink()
            elif argv == ["uplink-stop"]:
                hotspot.stop_uplink()
            elif argv == ["repair"]:
                hotspot.repair()
            elif argv == ["uninstall"]:
                hotspot.uninstall()
            elif argv == ["credentials"]:
                print(json.dumps(hotspot.status(reveal=True), ensure_ascii=False, indent=2))
            elif argv == ["reset-password"]:
                hotspot.reset_password()
            elif len(argv) == 2 and argv[0] == "install":
                hotspot.install(argv[1])
            elif len(argv) == 2 and argv[0] in ("apply", "expire"):
                if not re.fullmatch("[0-9a-f]{16}", argv[1]):
                    raise HotspotError("Identifiant d’essai Wi-Fi invalide.")
                (hotspot.apply if argv[0] == "apply" else hotspot.expire)(argv[1])
            else:
                raise HotspotError("Commande attendue : install INTERFACE, repair, recover, credentials ou reset-password.")
        if argv == ["reset-password"]:
            run("/usr/bin/systemctl", "try-restart", "picarousel.service", timeout=30)
    except (HotspotError, OSError, ValueError) as error:
        # Ne jamais journaliser une valeur fournie ou le détail d’un sous-processus.
        message = str(error) if isinstance(error, HotspotError) else "Le service Wi-Fi est occupé ou indisponible."
        if argv == ["serve"]:
            print(json.dumps({"error": message}))
        else:
            print(message, file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
