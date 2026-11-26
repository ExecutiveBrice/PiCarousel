import os
from pathlib import Path
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, SecretStr


HOTSPOT_ADDRESS = "192.168.4.1"
UPLOAD_OVERHEAD = 64 * 1024
MAX_UPLOAD_FILES = 8
MIB = 1024 * 1024
PositiveBytes = Annotated[int, Field(gt=0)]


class Settings(BaseModel):
    model_config = ConfigDict(frozen=True)

    data_dir: Path
    runtime_dir: Path | None = None
    api_key: SecretStr | None = None
    manage_system: bool = False
    disk_reserve_bytes: Annotated[int, Field(ge=0)] = 128 * MIB
    max_file_bytes: PositiveBytes = 128 * MIB
    max_batch_bytes: PositiveBytes = 256 * MIB
    upload_timeout_seconds: Annotated[int, Field(ge=1, le=3600)] = 600

    @classmethod
    def from_environment(cls) -> Self:
        return cls.model_validate({
            "data_dir": os.environ.get("PICAROUSEL_DATA_DIR", "data"),
            "runtime_dir": os.environ.get("PICAROUSEL_RUNTIME_DIR"),
            "api_key": os.environ.get("PICAROUSEL_API_KEY") or None,
            "manage_system": os.environ.get("PICAROUSEL_MANAGE_SYSTEM", "false"),
            "disk_reserve_bytes": os.environ.get("PICAROUSEL_DISK_RESERVE_BYTES", 128 * MIB),
            "max_file_bytes": os.environ.get("PICAROUSEL_MAX_FILE_BYTES", 128 * MIB),
            "max_batch_bytes": os.environ.get("PICAROUSEL_MAX_BATCH_BYTES", 256 * MIB),
            "upload_timeout_seconds": os.environ.get("PICAROUSEL_UPLOAD_TIMEOUT_SECONDS", 600),
        })
