import http.client
import json
import re
from urllib.request import Request, urlopen

from picarousel import __version__
from picarousel.models import ReleaseStatus


LATEST_RELEASE = "https://api.github.com/repos/ExecutiveBrice/PiCarousel/releases/latest"
VERSION_TAG = re.compile(r"v?([0-9]{1,16})\.([0-9]{1,16})\.([0-9]{1,16})")
MAX_RELEASE_BYTES = 256 * 1024


def version_numbers(tag: object) -> tuple[int, ...] | None:
    match = VERSION_TAG.fullmatch(tag) if isinstance(tag, str) else None
    return tuple(map(int, match.groups())) if match else None


def check_release() -> ReleaseStatus:
    request = Request(LATEST_RELEASE, headers={
        "Accept": "application/vnd.github+json",
        "User-Agent": "PiCarousel",
    })
    status = ReleaseStatus(installed_version=__version__)
    try:
        with urlopen(request, timeout=3) as response:
            body = response.read(MAX_RELEASE_BYTES + 1)
        if len(body) > MAX_RELEASE_BYTES:
            return status
        release = json.loads(body)
    except (OSError, ValueError, http.client.HTTPException):
        return status
    if not isinstance(release, dict):
        return status

    installed = version_numbers(__version__)
    latest = version_numbers(release.get("tag_name"))
    if latest is not None and installed is not None:
        status.latest_version = ".".join(map(str, latest))
        status.update_available = latest > installed
    return status
