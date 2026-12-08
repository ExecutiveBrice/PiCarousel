from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints, field_validator, model_validator


Identifier = Annotated[int, Field(ge=1, le=2**63 - 1)]
Duration = Annotated[float, Field(gt=0, le=86400, allow_inf_nan=False)]
PlaylistMode = Literal["sequential", "shuffle"]
Transition = Literal["cut", "fade", "slide"]
Fit = Literal["contain", "cover", "stretch"]
DisplayFormat = Literal["a4-portrait", "a4-landscape", "16:9", "4:5", "1:1", "9:16", "4:3"]
Background = Annotated[str, StringConstraints(pattern=r"^#[0-9a-fA-F]{6}$")]
Transport = Literal["playing", "paused"]
Command = Literal["play", "pause", "resume", "next", "previous", "finish-priority"]


Orientation = Literal["auto", "portrait", "landscape"]
Volume = Annotated[int, Field(ge=0, le=100)]


class InputModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ApiError(BaseModel):
    detail: str


class Health(BaseModel):
    status: Literal["ok"]


class MediaItem(BaseModel):
    id: int
    name: str
    kind: Literal["image", "video"]
    url: str
    wifi_qr: bool = False


class PlaylistMedia(MediaItem):
    fit: Fit
    display_format: DisplayFormat


class PublicPlaylist(BaseModel):
    items: list[PlaylistMedia]


class MediaDetails(MediaItem):
    format: str
    mime_type: str
    sha256: str | None
    size_bytes: int | None
    codec: str | None
    thumbnail_url: str | None


class DeletedMedia(BaseModel):
    ids: list[int]


class DiskUsage(BaseModel):
    total_bytes: int
    used_bytes: int
    free_bytes: int


class EntryInput(InputModel):
    media_id: Identifier
    fit: Fit | None = Field(default=None, description="Ajustement dans le cadre de ce média.")
    display_format: DisplayFormat = "a4-portrait"
    duration_seconds: Duration | None = None
    enabled: bool = True
    starts_at: AwareDatetime | None = None
    ends_at: AwareDatetime | None = None

    @field_validator("starts_at", "ends_at")
    @classmethod
    def normalize_date(cls, value: datetime | None) -> datetime | None:
        try:
            return value.astimezone(UTC) if value is not None else None
        except OverflowError as error:
            raise ValueError("Date hors des limites UTC.") from error

    @model_validator(mode="after")
    def ordered_dates(self):
        if self.starts_at is not None and self.ends_at is not None and self.starts_at >= self.ends_at:
            raise ValueError("La fin de diffusion doit suivre le début.")
        return self


class PlaylistInput(InputModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=120)]
    mode: PlaylistMode = "sequential"
    transition: Transition = "cut"
    fit: Fit = Field(default="contain", deprecated=True, description="Valeur historique pour les entrées sans ajustement.")
    background: Background = "#000000"
    audio: bool = False
    edit_revision: Annotated[int, Field(ge=0)] | None = None
    items: Annotated[list[EntryInput], Field(max_length=1000)] = Field(default_factory=list)

    @model_validator(mode="after")
    def unique_media(self):
        if len({item.media_id for item in self.items}) != len(self.items):
            raise ValueError("Un média ne peut figurer qu’une fois par playlist.")
        return self


class PlaylistSummary(BaseModel):
    id: int
    name: str
    mode: PlaylistMode
    transition: Transition
    fit: Fit = Field(json_schema_extra={"deprecated": True})
    background: Background
    audio: bool
    active: bool


class EntryDetails(EntryInput):
    fit: Fit


class PlaylistDetails(PlaylistSummary):
    edit_revision: int = 0
    items: list[EntryDetails]


class PriorityInput(InputModel):
    media_id: Identifier
    duration_seconds: Duration | None = None


class KioskAdvance(InputModel):
    playback_id: Annotated[str, Field(min_length=1, max_length=60, pattern=r"^\d+:[1-9]\d*$")]


class PlaybackMedia(PlaylistMedia):
    local_url: str


class PlaybackEntry(PlaybackMedia):
    duration_seconds: float | None
    scheduled: bool


class ScreenReport(InputModel):
    media_id: Identifier | None = None
    status: Literal["playing", "paused", "idle"]
    blackout: bool = False


class ScreenStatus(BaseModel):
    media: MediaItem | None
    status: Literal["playing", "paused", "idle"]
    blackout: bool


class PlayerState(BaseModel):
    playlist_id: int
    status: Literal["playing", "paused", "idle"]
    mode: PlaylistMode
    transition: Transition
    fit: Fit
    background: Background
    audio: bool
    source: Literal["playlist", "priority"] | None
    media: PlaybackMedia | None
    duration_seconds: float | None
    playback_id: str | None
    refresh_at: datetime | None
    transport: Transport
    command_revision: int
    queue: list[PlaybackEntry]
    next_media: PlaybackMedia | None
    orientation: Orientation
    volume: Volume
    blackout: bool
    blackout_until: datetime | None = None
    displayed: ScreenStatus | None = None
    clock_trusted: bool = True


class DisplaySettings(InputModel):
    orientation: Orientation = "auto"
    duration_seconds: Duration = 8
    transition: Transition = "cut"
    fit: Fit = Field(default="contain", deprecated=True)


class OutputInput(InputModel):
    volume: Volume | None = None
    blackout_seconds: Annotated[int, Field(ge=0, le=3600)] | None = None



class ClockInput(InputModel):
    datetime: AwareDatetime


class ClockStatus(BaseModel):
    datetime: AwareDatetime
    trusted: bool


class ReleaseStatus(BaseModel):
    installed_version: str
    latest_version: str | None = None
    update_available: bool = False


UPDATE_IN_PROGRESS = {"checking", "downloading", "verifying", "installing", "rebooting"}


class UpdateStatus(BaseModel):
    phase: Literal["unavailable", "unconfigured", "idle", "checking", "downloading",
                   "verifying", "installing", "rebooting", "updated", "current", "failed"]
    package_digest: str | None = None
    error: Literal["network", "release", "download", "hotspot", "verify", "install",
                   "reboot", "interrupted", "space"] | None = None


class SystemDiagnostic(BaseModel):
    catalog_ready: bool
    read_only: bool | None
    disk_free_bytes: int | None
    disk_reserve_bytes: int
    imports_blocked: bool
    temperature_c: float | None
    thermal_warning: bool
    clock: ClockStatus
    kiosk_reporting: bool
    fallback_available: bool
    hotspot_active: bool
