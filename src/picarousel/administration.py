import json
import socket
import subprocess
import time
from pathlib import Path
from threading import Lock
from typing import Annotated, Literal

from pydantic import BaseModel, SecretStr, StringConstraints, field_validator

from picarousel.config import HOTSPOT_ADDRESS, Settings
from picarousel.errors import DomainError
from picarousel.models import UPDATE_IN_PROGRESS, InputModel, UpdateStatus


UPDATE_UNIT = "picarousel-update.service"
ONLINE_UPDATE_UNIT = "picarousel-update-online.service"
UPDATE_STATUS = "/var/lib/picarousel-update/status.json"
UPDATE_PUBLIC_KEY = "/etc/picarousel/update-public.pem"
BOOT_ID = "/proc/sys/kernel/random/boot_id"


class HostnameInput(InputModel):
    hostname: Annotated[str, StringConstraints(
        min_length=1, max_length=63, pattern=r"^[a-zA-Z0-9]([a-zA-Z0-9-]*[a-zA-Z0-9])?$"
    )]


class HotspotInput(InputModel):
    ssid: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=32)]
    password: SecretStr | None = None

    @field_validator("ssid")
    @classmethod
    def validate_ssid(cls, value: str) -> str:
        if len(value.encode()) > 32 or not value.isprintable():
            raise ValueError("Le nom Wi-Fi doit contenir au plus 32 octets imprimables.")
        return value

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            secret = value.get_secret_value()
            if not (8 <= len(secret) <= 63 and secret.isascii() and secret.isprintable()):
                raise ValueError("Le mot de passe Wi-Fi doit contenir entre 8 et 63 caractères ASCII imprimables.")
        return value


class HotspotConfirmation(InputModel):
    trial_id: Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{16}$")]


class HotspotStatus(BaseModel):
    profile: str = "PiCarousel-hotspot"
    ssid: str | None = None
    address: str = HOTSPOT_ADDRESS
    interface: str | None = None
    active: bool = False
    manageable: bool = False
    phase: Literal["queued", "trial", "rolled_back"] | None = None
    pending_ssid: str | None = None
    trial_id: str | None = None
    deadline: int | None = None


class SystemStatus(BaseModel):
    hostname: str
    temperature_c: float | None
    cpu_percent: float | None
    memory_percent: float | None
    uptime_seconds: int | None
    manageable: bool
    max_file_bytes: int
    max_batch_bytes: int


def read_text(path: str) -> str:
    try:
        return Path(path).read_text().strip()
    except OSError:
        return ""


def memory_percent() -> float | None:
    values = {}
    for line in read_text("/proc/meminfo").splitlines():
        name, _, value = line.partition(":")
        if name in ("MemTotal", "MemAvailable"):
            fields = value.split()
            if fields and fields[0].isdigit():
                values[name] = int(fields[0])
    total = values.get("MemTotal", 0)
    if total and "MemAvailable" in values:
        return round(100 * (1 - values["MemAvailable"] / total), 1)
    return None


class LocalSystem:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.cpu_sample: tuple[int, int] | None = None
        self.lock = Lock()

    def cpu_percent(self) -> float | None:
        with self.lock:
            first = read_text("/proc/stat").splitlines()
            fields = first[0].split() if first else []
            if len(fields) < 6 or fields[0] != "cpu" or not all(field.isdigit() for field in fields[1:9]):
                return None
            ticks = [int(field) for field in fields[1:9]]
            total = sum(ticks)
            idle = ticks[3] + ticks[4]
            previous = self.cpu_sample
            self.cpu_sample = (total, idle)
            if previous is not None and total > previous[0]:
                return round(100 * max(0, 1 - (idle - previous[1]) / (total - previous[0])), 1)
            return None

    def status(self) -> SystemStatus:
        thermal = read_text("/sys/class/thermal/thermal_zone0/temp")
        uptime = read_text("/proc/uptime").split()
        try:
            uptime_seconds = int(float(uptime[0])) if uptime else None
        except (ValueError, OverflowError):
            uptime_seconds = None
        return SystemStatus(
            hostname=read_text("/etc/hostname") or socket.gethostname(),
            temperature_c=int(thermal) / 1000 if thermal.lstrip("-").isdigit() else None,
            cpu_percent=self.cpu_percent(), memory_percent=memory_percent(), uptime_seconds=uptime_seconds,
            manageable=self.settings.manage_system, max_file_bytes=self.settings.max_file_bytes,
            max_batch_bytes=self.settings.max_batch_bytes,
        )

    @staticmethod
    def run(*command: str) -> str:
        try:
            result = subprocess.run(command, capture_output=True, text=True, timeout=8, check=True)
        except (OSError, subprocess.SubprocessError) as error:
            raise DomainError(503, f"{command[0]} indisponible ou opération refusée par le système.") from error
        return result.stdout.strip()

    def ensure_management(self) -> None:
        if not self.settings.manage_system:
            raise DomainError(503, "La gestion du système doit être activée sur le Raspberry Pi.")

    def rename(self, hostname: str) -> HostnameInput:
        self.ensure_management()
        self.run("hostnamectl", "--static", "set-hostname", hostname.lower())
        return HostnameInput(hostname=hostname.lower())

    def update_status(self) -> UpdateStatus:
        if not self.settings.manage_system:
            return UpdateStatus(phase="unavailable")
        try:
            output = self.run("systemctl", "show", "--property=LoadState,ActiveState", UPDATE_UNIT, ONLINE_UPDATE_UNIT)
            units = [dict(line.split("=", 1) for line in block.splitlines()) for block in output.split("\n\n")]
        except (DomainError, ValueError):
            return UpdateStatus(phase="unavailable")
        if not any(unit.get("LoadState") == "loaded" for unit in units):
            return UpdateStatus(phase="unavailable")
        if not read_text(UPDATE_PUBLIC_KEY):
            return UpdateStatus(phase="unconfigured")
        states = {unit.get("ActiveState") for unit in units if unit.get("LoadState") == "loaded"}
        active = bool(states & {"activating", "active", "deactivating", "reloading"})
        try:
            record = json.loads(read_text(UPDATE_STATUS) or "{}")
            status = UpdateStatus.model_validate({"phase": "idle", **record})
        except (TypeError, ValueError):
            record = {}
            status = UpdateStatus(phase="idle")
        if status.phase == "rebooting":
            boot_id = read_text(BOOT_ID)
            if boot_id and record.get("boot_id") and record["boot_id"] != boot_id:
                return UpdateStatus(phase="updated", package_digest=status.package_digest)
            started = record.get("monotonic")
            if not active and isinstance(started, (int, float)) and time.monotonic() - started > 120:
                return UpdateStatus(phase="failed", package_digest=status.package_digest, error="reboot")
        if active and status.phase not in UPDATE_IN_PROGRESS:
            return UpdateStatus(phase="verifying")
        if not active and (status.phase in UPDATE_IN_PROGRESS - {"rebooting"}
                           or (status.phase == "idle" and "failed" in states)):
            return UpdateStatus(phase="failed", package_digest=status.package_digest, error="interrupted")
        return status

    def start_update(self) -> UpdateStatus:
        self.ensure_management()
        self.run("systemctl", "--no-ask-password", "start", UPDATE_UNIT)
        return UpdateStatus(phase="verifying")

    def start_online_update(self, options: HotspotInput | None) -> UpdateStatus:
        self.ensure_management()
        if options is not None:
            if options.password is None:
                raise DomainError(400, "Indiquez le mot de passe du Wi-Fi Internet.")
            self.hotspot_exchange("configure-uplink", ssid=options.ssid, password=options.password.get_secret_value())
        self.run("systemctl", "--no-ask-password", "start", ONLINE_UPDATE_UNIT)
        return UpdateStatus(phase="checking")

    @staticmethod
    def hotspot_exchange(operation: str, **fields) -> dict:
        if not hasattr(socket, "AF_UNIX"):
            raise DomainError(503, "Le service local du point d'accès est indisponible.")
        request = json.dumps({"operation": operation, **fields}).encode() + b"\n"
        try:
            with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
                client.settimeout(8)
                client.connect("/run/picarousel-hotspot.sock")
                client.sendall(request)
                with client.makefile("rb") as stream:
                    response = json.loads(stream.readline(8192))
        except (OSError, ValueError) as error:
            raise DomainError(503, "Le service local du point d’accès est indisponible.") from error
        if response.get("error"):
            raise DomainError(409, response["error"])
        return response["result"]

    def hotspot(self) -> HotspotStatus:
        try:
            return HotspotStatus(**self.hotspot_exchange("status"))
        except DomainError as error:
            if error.status == 503:
                return HotspotStatus()
            raise

    def configure_hotspot(self, options: HotspotInput) -> HotspotStatus:
        password = options.password.get_secret_value() if options.password is not None else None
        return HotspotStatus(**self.hotspot_exchange("configure", ssid=options.ssid, password=password))

    def confirm_hotspot(self, trial_id: str) -> HotspotStatus:
        return HotspotStatus(**self.hotspot_exchange("confirm", trial_id=trial_id))

    def hotspot_qr(self, kind: str) -> bytes:
        if kind == "admin":
            payload = f"http://{HOTSPOT_ADDRESS}/"
        else:
            payload = self.wifi_connection_payload()
            if payload is None:
                raise DomainError(404, "Le point d’accès doit d’abord être installé.")
        return self.encode_qr(payload)

    def wifi_connection_payload(self, *, confirmed: bool = False) -> str | None:
        result = self.hotspot_exchange("confirmed-credentials" if confirmed else "credentials")
        if result.get("password") and result.get("ssid"):
            return wifi_payload(result["ssid"], result["password"])
        return None

    @staticmethod
    def encode_qr(payload: str) -> bytes:
        try:
            return subprocess.run(
                ["qrencode", "-t", "PNG", "-m", "4", "-s", "6", "-o", "-"],
                input=payload.encode(), capture_output=True, timeout=5, check=True,
            ).stdout
        except (OSError, subprocess.SubprocessError) as error:
            raise DomainError(503, "Installez qrencode sur le Raspberry Pi pour générer les QR codes.") from error


def wifi_payload(ssid: str, password: str) -> str:
    def escape(value: str) -> str:
        return "".join(("\\" if char in '\\;,:"' else "") + char for char in value)

    return f"WIFI:T:WPA;S:{escape(ssid)};P:{escape(password)};;"
