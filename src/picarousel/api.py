import asyncio
import errno
import logging
import sqlite3
import time
from collections.abc import AsyncGenerator, Callable
from datetime import UTC, datetime
from pathlib import Path as FilePath
from tempfile import NamedTemporaryFile
from typing import Annotated, Literal, TypeVar

from fastapi import APIRouter, Depends, Header, Path, Query, Request, Response, WebSocket
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import FileResponse
from starlette.formparsers import MultiPartException, MultiPartParser
from starlette.requests import ClientDisconnect, HTTPConnection
from starlette.datastructures import UploadFile

from picarousel.administration import HostnameInput, HotspotConfirmation, HotspotInput, HotspotStatus, SystemStatus
from picarousel.catalog import MEDIA_TYPES, Catalog
from picarousel.config import MAX_UPDATE_BYTES, MAX_UPLOAD_FILES, UPDATE_INBOX, Settings
from picarousel.errors import DomainError
from picarousel.media import MediaLibrary, Upload
from picarousel.models import (
    ApiError, ClockInput, ClockStatus, Command, DeletedMedia, DiskUsage, DisplaySettings, Health, KioskAdvance, MediaDetails, OutputInput, PlayerState,
    PlaylistDetails, PlaylistInput, PlaylistSummary, PriorityInput, PublicPlaylist, ReleaseStatus, ScreenReport, ScreenStatus, SystemDiagnostic,
    UPDATE_IN_PROGRESS, UpdateStatus,
)
from picarousel.playback import media_item
from picarousel.releases import check_release
from picarousel.resilience import EARLIEST, LATEST, temperature


router = APIRouter(prefix="/api/v1")
public_files = APIRouter()
logger = logging.getLogger(__name__)
ResourceId = Annotated[int, Path(ge=1, le=2**63 - 1)]
T = TypeVar("T")
LOOPBACK = {"127.0.0.1", "::1", "localhost"}
PLAYLIST_BODY_BYTES = 512 * 1024
PLAYER_BODY_BYTES = 4096
PRIVATE_MEDIA_HEADERS = {"Cache-Control": "no-store", "Cross-Origin-Resource-Policy": "same-origin"}


def errors(*codes: int) -> dict:
    descriptions = {
        400: "Formulaire d’import invalide",
        403: "Endpoint réservé au kiosque local", 404: "Ressource introuvable",
        408: "Délai de réception dépassé", 409: "Conflit avec l’état actuel", 413: "Taille maximale dépassée",
        415: "Format ou contenu média non pris en charge",
        503: "Catalogue ou outil local indisponible", 507: "Espace disque insuffisant",
    }
    return {code: {"model": ApiError, "description": descriptions[code]} for code in codes}


def same_origin(connection: HTTPConnection) -> bool:
    origin = connection.headers.get("origin")
    scheme = {"ws": "http", "wss": "https"}.get(connection.url.scheme, connection.url.scheme)
    return origin is None or origin == f"{scheme}://{connection.url.netloc}"


def prepare_admin_request(request: Request, response: Response) -> None:
    if request.method not in {"GET", "HEAD", "OPTIONS"} and not same_origin(request):
        raise DomainError(403, "Origine de la requête refusée.")
    response.headers["Cache-Control"] = "no-store"


def is_local_kiosk(connection: HTTPConnection) -> bool:
    peer = connection.client
    return (peer is not None and peer.host in {"127.0.0.1", "::1"}
            and connection.url.hostname in LOOPBACK and same_origin(connection))


def require_kiosk(request: Request) -> None:
    if not is_local_kiosk(request):
        raise DomainError(403, "Le kiosque est accessible uniquement depuis le Raspberry Pi.")


admin = APIRouter(dependencies=[Depends(prepare_admin_request)], responses={
    **errors(503), 403: {"model": ApiError, "description": "Origine de la requête refusée"},
})
kiosk = APIRouter(prefix="/kiosk", dependencies=[Depends(require_kiosk)], responses=errors(403, 503))


async def mutate(request: Request, operation: Callable[..., T], *args, publish=False) -> T:
    result = await run_in_threadpool(operation, *args)
    if publish:
        await run_in_threadpool(request.app.state.fallback.publish)
    request.app.state.events.changed()
    return result


@router.get("/health", tags=["Système"], responses=errors(503))
def health(request: Request, response: Response) -> Health:
    """Vérifie l’accès au catalogue SQLite."""
    catalog: Catalog = request.app.state.catalog
    try:
        catalog.check_ready()
    except sqlite3.Error as error:
        logger.warning("Catalogue indisponible (%s).", error)
        raise DomainError(503, "Catalogue indisponible.") from error
    response.headers["Cache-Control"] = "no-store"
    return Health(status="ok")


@router.get("/playlist", tags=["Lecture publique"], responses=errors(503))
def playlist(request: Request, response: Response) -> PublicPlaylist:
    """Liste les médias actuellement diffusables de la playlist active."""
    response.headers["Cache-Control"] = "no-store"
    return PublicPlaylist(items=request.app.state.playback.public_playlist())


def file_responses(mime_types) -> dict:
    return {
        200: {"description": "Fichier complet", "content": {
            mime: {"schema": {"type": "string", "format": "binary"}} for mime in mime_types
        }},
        206: {"description": "Plage d’octets du fichier"},
        416: {"description": "Plage d’octets hors limites"},
        **errors(404, 503),
    }


@public_files.get(
    "/media/{media_id}", response_class=FileResponse, tags=["Lecture publique"],
    responses=file_responses(MEDIA_TYPES.values()),
)
def media_content(
    media_id: ResourceId, request: Request,
) -> FileResponse:
    """Récupère un média local avec prise en charge de Range."""
    catalog: Catalog = request.app.state.catalog
    media = catalog.get_media(media_id)
    if media is not None:
        path = catalog.media_path(media_id, media["format"])
        if catalog.is_regular_file(path):
            return FileResponse(path, media_type=MEDIA_TYPES[media["format"]],
                                headers={"X-Content-Type-Options": "nosniff",
                                         **(PRIVATE_MEDIA_HEADERS if media["wifi_qr"] else {"Cache-Control": "private, max-age=300"})})
    raise DomainError(404, "Média introuvable.")


@public_files.get(
    "/media/{media_id}/thumbnail", response_class=FileResponse, tags=["Lecture publique"],
    responses=file_responses(["image/jpeg"]),
)
def media_thumbnail(media_id: ResourceId, request: Request) -> FileResponse:
    """Récupère la miniature JPEG."""
    catalog: Catalog = request.app.state.catalog
    path = catalog.thumbnail_path(media_id)
    media = catalog.get_media(media_id)
    if media is not None and catalog.is_regular_file(path):
        headers = {"X-Content-Type-Options": "nosniff"}
        if media["wifi_qr"]:
            headers.update(PRIVATE_MEDIA_HEADERS)
        return FileResponse(path, media_type="image/jpeg", headers=headers)
    raise DomainError(404, "Miniature introuvable.")


def media_details(row: sqlite3.Row, catalog: Catalog) -> MediaDetails:
    thumbnail = catalog.thumbnail_path(row["id"])
    return MediaDetails(
        **media_item(row).model_dump(), format=row["format"], mime_type=MEDIA_TYPES[row["format"]],
        sha256=row["sha256"], size_bytes=row["size_bytes"], codec=row["codec"],
        thumbnail_url=f"/api/v1/media/{row['id']}/thumbnail" if catalog.is_regular_file(thumbnail) else None,
    )


@admin.get("/media", tags=["Médiathèque"])
def media_list(request: Request, limit: Annotated[int, Query(ge=1, le=500)] = 100,
               offset: Annotated[int, Query(ge=0, le=2**63 - 1)] = 0) -> list[MediaDetails]:
    """Liste les médias du catalogue, paginés par identifiant croissant."""
    catalog: Catalog = request.app.state.catalog
    return [media_details(row, catalog) for row in catalog.list_media(limit, offset)]


@admin.get("/media/disk", tags=["Médiathèque"])
def disk(request: Request) -> DiskUsage:
    """Retourne l’espace en octets du système de fichiers de la médiathèque."""
    return DiskUsage(**request.app.state.library.disk_usage())


class UploadParser(MultiPartParser):
    """Applique les limites pendant la réception et exige la borne finale."""

    def __init__(self, request: Request, chunks: AsyncGenerator[bytes, None], settings: Settings) -> None:
        super().__init__(request.headers, self.require_completion(chunks), max_files=MAX_UPLOAD_FILES, max_fields=0)
        self.settings = settings
        self.file_bytes = 0
        self.total_bytes = 0
        self.complete = False

    def on_part_begin(self) -> None:
        super().on_part_begin()
        self.file_bytes = 0

    def on_part_data(self, data: bytes, start: int, end: int) -> None:
        self.file_bytes += end - start
        self.total_bytes += end - start
        if self.file_bytes > self.settings.max_file_bytes or self.total_bytes > self.settings.max_batch_bytes:
            raise DomainError(413, "Limite de taille d’import dépassée.")
        super().on_part_data(data, start, end)

    def on_end(self) -> None:
        self.complete = True

    async def require_completion(self, chunks: AsyncGenerator[bytes, None]) -> AsyncGenerator[bytes, None]:
        async for chunk in chunks:
            yield chunk
        if not self.complete:
            raise MultiPartException("Formulaire multipart incomplet.")


@admin.post(
    "/media", status_code=201, tags=["Médiathèque"],
    responses=errors(400, 408, 409, 413, 415, 503, 507),
    openapi_extra={"requestBody": {"required": True, "content": {"multipart/form-data": {"schema": {
        "type": "object", "required": ["files"], "properties": {"files": {
            "type": "array", "minItems": 1, "maxItems": MAX_UPLOAD_FILES,
            "items": {"type": "string", "format": "binary"},
        }},
    }}}}},
)
async def upload_media(request: Request) -> list[MediaDetails]:
    """Importe un ou plusieurs fichiers multipart `files`. Le lot est indivisible."""
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "multipart/form-data":
        raise DomainError(415, "Formulaire multipart/form-data attendu.")
    library: MediaLibrary = request.app.state.library
    settings: Settings = request.app.state.settings
    upload_lock = request.app.state.upload_lock
    if upload_lock.locked():
        raise DomainError(409, "Un import ou une récupération est en cours. Réessayez ensuite.")

    def check_temperature() -> None:
        if (heat := temperature()) is not None and heat >= 80:
            raise DomainError(503, "Import suspendu pendant la surchauffe. La diffusion reste prioritaire.")

    try:
        async with upload_lock:
            check_temperature()
            length = request.headers.get("content-length", "")
            size = int(length) if length.isascii() and length.isdigit() and len(length) <= 15 else 0
            await run_in_threadpool(library.check_capacity, size * 2)
            async def chunks():
                received = 0
                next_check = 0
                async for chunk in request.stream():
                    received += len(chunk)
                    if received >= next_check:
                        await run_in_threadpool(library.check_capacity, received + len(chunk))
                        next_check = received + 1024 * 1024
                    yield chunk

            parser = UploadParser(request, chunks(), settings)
            async with asyncio.timeout(settings.upload_timeout_seconds):
                form = await parser.parse()
            try:
                files = form.getlist("files")
                if not files or len(files) != len(form.multi_items()) or not all(
                    isinstance(file, UploadFile) and file.filename is not None for file in files
                ):
                    raise DomainError(400, "Au moins un fichier multipart nommé files est requis.")
                uploads = [Upload(file.filename, file.file, file.size) for file in files]
                check_temperature()
                rows = await mutate(request, library.import_files, uploads)
            finally:
                await form.close()
    except MultiPartException as error:
        raise DomainError(400, str(error)) from error
    except ClientDisconnect as error:
        raise DomainError(400, "Transfert interrompu avant validation.") from error
    except TimeoutError as error:
        raise DomainError(408, "Délai maximal de réception de l’import dépassé.") from error
    except OSError as error:
        if error.errno in (errno.ENOSPC, errno.EDQUOT):
            raise DomainError(507, "Espace disque insuffisant.") from error
        raise
    return [media_details(row, library.catalog) for row in rows]


@admin.delete("/media/unused", tags=["Médiathèque"], responses=errors(507))
async def delete_unused(request: Request) -> DeletedMedia:
    """Supprime les médias absents de toutes les playlists et inutilisés par le lecteur."""
    ids = await mutate(request, request.app.state.library.delete)
    return DeletedMedia(ids=ids)


@admin.delete("/media/{media_id}", tags=["Médiathèque"], responses=errors(404, 409, 507))
async def delete_media(media_id: ResourceId, request: Request) -> DeletedMedia:
    """Supprime un média individuel inutilisé."""
    ids = await mutate(request, request.app.state.library.delete, media_id)
    return DeletedMedia(ids=ids)


@admin.get("/playlists", tags=["Playlists"])
def playlists(request: Request) -> list[PlaylistSummary]:
    """Liste les playlists et indique laquelle est active."""
    return request.app.state.playback.list_playlists()


@admin.post("/playlists", status_code=201, tags=["Playlists"], max_body_size=PLAYLIST_BODY_BYTES,
            responses=errors(404, 409, 413, 507))
async def create_playlist(request: Request, definition: PlaylistInput) -> PlaylistDetails:
    """Crée une playlist. L’ordre du tableau items détermine l’ordre de diffusion."""
    return await mutate(request, request.app.state.playback.save_playlist, definition)


@admin.get("/playlists/{playlist_id}", tags=["Playlists"], responses=errors(404))
def get_playlist(playlist_id: ResourceId, request: Request) -> PlaylistDetails:
    """Retourne toutes les entrées, y compris les médias désactivés et planifiés."""
    return request.app.state.playback.get_playlist(playlist_id)


@admin.put("/playlists/{playlist_id}", tags=["Playlists"], max_body_size=PLAYLIST_BODY_BYTES,
           responses=errors(404, 409, 413, 507))
async def replace_playlist(playlist_id: ResourceId, request: Request, definition: PlaylistInput) -> PlaylistDetails:
    """Remplace les réglages et toutes les entrées de la playlist dans une transaction."""
    return await mutate(request, request.app.state.playback.save_playlist, definition, playlist_id, publish=True)


@admin.delete("/playlists/{playlist_id}", status_code=204, tags=["Playlists"], responses=errors(404, 409, 507))
async def delete_playlist(playlist_id: ResourceId, request: Request) -> Response:
    """Supprime une playlist inactive. Les médias restent dans la médiathèque."""
    await mutate(request, request.app.state.playback.delete_playlist, playlist_id)
    return Response(status_code=204)


@admin.post("/playlists/{playlist_id}/activate", tags=["Playlists"], responses=errors(404, 507))
async def activate_playlist(playlist_id: ResourceId, request: Request, immediate: bool = False) -> PlayerState:
    """Sélectionne une playlist pour la prochaine transition. immediate=true l’affiche immédiatement."""
    return await mutate(request, request.app.state.playback.activate, playlist_id, immediate, publish=True)


@admin.get("/player/state", tags=["Lecteur"])
def player_state(request: Request) -> PlayerState:
    """Retourne l’état, le média courant et sa durée dans le kiosque."""
    state = request.app.state.playback.state()
    report = request.app.state.screen_report
    if report is not None and time.monotonic() - report[0] < 85:
        state.displayed = report[1]
    return state


@admin.post("/player/commands/{command}", tags=["Lecteur"], responses=errors(409, 507))
async def player_command(command: Command, request: Request) -> PlayerState:
    """Redémarre, met en pause, reprend, navigue ou termine l’affichage prioritaire."""
    return await mutate(request, request.app.state.playback.command, command)


@admin.post("/player/priority", tags=["Lecteur"], max_body_size=PLAYER_BODY_BYTES,
            responses=errors(404, 413, 507))
async def player_priority(request: Request, show: PriorityInput) -> PlayerState:
    """Affiche un média immédiatement et conserve la position de reprise de la playlist."""
    return await mutate(request, request.app.state.playback.show, show)


@admin.put("/player/output", tags=["Lecteur"], max_body_size=PLAYER_BODY_BYTES, responses=errors(413, 507))
async def player_output(request: Request, output: OutputInput) -> PlayerState:
    """Règle le volume du kiosque et la durée de l’écran noir en secondes."""
    return await mutate(request, request.app.state.playback.set_output, output, publish=True)


@admin.get("/system/status", tags=["Système"])
def system_status(request: Request) -> SystemStatus:
    """Mesure l’état local du Raspberry Pi."""
    return request.app.state.system.status()


@admin.get("/system/update/available", tags=["Système"])
def available_update() -> ReleaseStatus:
    """Compare la version installée à la dernière version stable publiée sur GitHub."""
    return check_release()


@admin.get("/system/update", tags=["Système"])
def update_status(request: Request) -> UpdateStatus:
    """Consulte l'état de la mise à jour et du redémarrage du Raspberry Pi."""
    return request.app.state.system.update_status()


def require_update_ready(system) -> None:
    status = system.update_status()
    if status.phase in UPDATE_IN_PROGRESS:
        raise DomainError(409, "Une mise à jour est déjà en cours.")
    if status.phase in {"unavailable", "unconfigured"}:
        raise DomainError(503, "Installez le service et configurez la clé publique sur le Raspberry Pi.")


@admin.post("/system/update/online", status_code=202, tags=["Système"], max_body_size=4096,
            responses=errors(400, 409, 413))
async def start_online_update(request: Request, options: HotspotInput | None = None) -> UpdateStatus:
    """Recherche et installe une version stable signée, avec un Wi-Fi Internet de secours facultatif."""
    state = request.app.state
    if state.upload_lock.locked():
        raise DomainError(409, "Un autre transfert est en cours.")
    async with state.upload_lock:
        await run_in_threadpool(require_update_ready, state.system)
        return await run_in_threadpool(state.system.start_online_update, options)


@admin.post(
    "/system/update", status_code=202, tags=["Système"], max_body_size=MAX_UPDATE_BYTES,
    responses=errors(400, 408, 409, 413, 415, 507),
    openapi_extra={"requestBody": {"required": True, "content": {
        "application/octet-stream": {"schema": {"type": "string", "format": "binary"}},
    }}},
)
async def start_update(request: Request) -> UpdateStatus:
    """Reçoit un paquet signé et lance sa validation et son installation hors ligne."""
    state = request.app.state
    state.system.ensure_management()
    if request.headers.get("content-type") != "application/octet-stream":
        raise DomainError(415, "Envoyez un paquet PiCarousel en application/octet-stream.")
    length = request.headers.get("content-length", "")
    if not length.isascii() or not length.isdecimal() or len(length) > 12 or int(length) == 0:
        raise DomainError(400, "La taille du paquet doit être indiquée.")
    size = int(length)
    if size > MAX_UPDATE_BYTES:
        raise DomainError(413, "Le paquet ne peut pas dépasser 1 Gio.")
    if state.upload_lock.locked():
        raise DomainError(409, "Un autre transfert est en cours.")
    async with state.upload_lock:
        await run_in_threadpool(require_update_ready, state.system)
        await run_in_threadpool(state.library.check_capacity, size * 2)
        directory = state.catalog.data_dir
        inbox = directory / UPDATE_INBOX
        handle = NamedTemporaryFile(dir=directory, prefix=".picarousel-update-", delete=False)
        temporary = FilePath(handle.name)
        try:
            received = 0
            with handle:
                async with asyncio.timeout(1800):
                    async for chunk in request.stream():
                        received += len(chunk)
                        if received > size:
                            raise DomainError(400, "La taille reçue dépasse la taille annoncée.")
                        await run_in_threadpool(handle.write, chunk)
            if received != size:
                raise DomainError(400, "Transfert incomplet.")
            temporary.replace(inbox)
            try:
                return await run_in_threadpool(state.system.start_update)
            except DomainError:
                inbox.unlink(missing_ok=True)
                raise
        except ClientDisconnect as error:
            raise DomainError(400, "Transfert interrompu.") from error
        except TimeoutError as error:
            raise DomainError(408, "Délai de transfert du paquet dépassé.") from error
        finally:
            temporary.unlink(missing_ok=True)


settings_router = APIRouter(prefix="/settings")


@settings_router.get("/clock", tags=["Paramètres"])
def get_clock(request: Request) -> ClockStatus:
    """Indique si l’horloge peut servir à la programmation."""
    now = datetime.now(UTC)
    return ClockStatus(datetime=now, trusted=request.app.state.clock.trusted(now))


@settings_router.put("/clock", tags=["Paramètres"], max_body_size=PLAYER_BODY_BYTES, responses=errors(409, 413))
async def set_clock(request: Request, value: ClockInput) -> ClockStatus:
    """Règle manuellement l’heure système. Cette opération désactive la synchronisation NTP."""
    stamp = value.datetime
    if not EARLIEST <= stamp < LATEST:
        raise DomainError(409, "La date doit être comprise entre 2024 et 2099.")
    epoch = int(stamp.timestamp())
    await run_in_threadpool(request.app.state.system.hotspot_exchange, "set-clock", epoch=epoch)
    await run_in_threadpool(request.app.state.clock.confirm, epoch)
    request.app.state.events.changed()
    return get_clock(request)


@settings_router.get("/diagnostic", tags=["Système"])
def diagnostic(request: Request) -> SystemDiagnostic:
    """Retourne les états dégradés, même si SQLite ne répond plus."""
    state = request.app.state
    try:
        state.catalog.check_ready()
        ready = True
    except (OSError, sqlite3.Error):
        ready = False
    try:
        readonly = state.catalog.readonly()
        free = state.library.disk_usage()["free_bytes"]
    except OSError:
        readonly, free = None, None
    try:
        active = state.system.hotspot().active
    except DomainError:
        active = False
    heat = temperature()
    reserve = state.settings.disk_reserve_bytes
    report = state.screen_report
    return SystemDiagnostic(
        catalog_ready=ready, read_only=readonly, disk_free_bytes=free, disk_reserve_bytes=reserve,
        imports_blocked=readonly is not False or free is None or free <= reserve or (heat is not None and heat >= 80),
        temperature_c=heat, thermal_warning=heat is not None and heat >= 75, clock=get_clock(request),
        kiosk_reporting=report is not None and time.monotonic() - report[0] < 85,
        fallback_available=state.fallback.path.is_file(), hotspot_active=active,
    )


@settings_router.get("/display", tags=["Paramètres"])
def get_display(request: Request) -> DisplaySettings:
    """Retourne l’orientation et les réglages de diffusion par défaut."""
    return request.app.state.playback.display_settings()


@settings_router.put("/display", tags=["Paramètres"], max_body_size=PLAYER_BODY_BYTES, responses=errors(413, 507))
async def put_display(request: Request, settings: DisplaySettings) -> DisplaySettings:
    """Enregistre les réglages d’affichage."""
    return await mutate(request, request.app.state.playback.set_display_settings, settings, publish=True)


@settings_router.put("/hostname", tags=["Paramètres"], max_body_size=PLAYER_BODY_BYTES, responses=errors(413))
def put_hostname(request: Request, options: HostnameInput) -> HostnameInput:
    """Modifie le nom système du Raspberry Pi."""
    return request.app.state.system.rename(options.hostname)


@settings_router.get("/hotspot", tags=["Paramètres"])
def get_hotspot(request: Request) -> HotspotStatus:
    """Retourne le profil NetworkManager et son SSID."""
    return request.app.state.system.hotspot()


@settings_router.put("/hotspot", tags=["Paramètres"], max_body_size=PLAYER_BODY_BYTES, responses=errors(409, 413))
def put_hotspot(request: Request, options: HotspotInput) -> HotspotStatus:
    """Planifie un essai du nouveau réseau avec retour arrière automatique."""
    return request.app.state.system.configure_hotspot(options)


@settings_router.post("/hotspot/confirm", tags=["Paramètres"], max_body_size=PLAYER_BODY_BYTES, responses=errors(409, 413))
async def confirm_hotspot(request: Request, confirmation: HotspotConfirmation) -> HotspotStatus:
    """Confirme l’essai du hotspot après reconnexion."""
    state = request.app.state
    result = await run_in_threadpool(state.system.confirm_hotspot, confirmation.trial_id)
    async with state.upload_lock:
        if await run_in_threadpool(state.sync_wifi_qr):
            await run_in_threadpool(state.fallback.publish)
            state.events.changed()
    return result


@settings_router.get("/hotspot/qr/{kind}", tags=["Paramètres"], responses={
    200: {"description": "QR code PNG", "content": {"image/png": {"schema": {"type": "string", "format": "binary"}}}},
    **errors(404, 409),
})
def hotspot_qr(request: Request, kind: Literal["wifi", "admin"]) -> Response:
    """Encode localement la connexion Wi-Fi ou l’adresse de l’administration."""
    return Response(request.app.state.system.hotspot_qr(kind), media_type="image/png",
                    headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


admin.include_router(settings_router)


@kiosk.get("/state", tags=["Kiosque"])
def kiosk_state(request: Request, response: Response) -> PlayerState:
    """Retourne l’état au kiosque tournant sur le Raspberry Pi."""
    response.headers["Cache-Control"] = "no-store"
    return request.app.state.playback.state()


@kiosk.post("/advance", tags=["Kiosque"], max_body_size=PLAYER_BODY_BYTES, responses=errors(409, 413, 507))
async def kiosk_advance(
    request: Request, end: KioskAdvance,
    kiosk_header: Annotated[str, Header(alias="X-PiCarousel-Kiosk")],
) -> PlayerState:
    """Signale une fin de média. L’identifiant d’affichage empêche les avances tardives."""
    if kiosk_header != "1":
        raise DomainError(403, "En-tête de kiosque invalide.")
    return await mutate(request, request.app.state.playback.advance, end.playback_id)


@kiosk.post("/report", tags=["Kiosque"], status_code=204, max_body_size=PLAYER_BODY_BYTES)
def kiosk_report(request: Request, report: ScreenReport,
                 kiosk_header: Annotated[str, Header(alias="X-PiCarousel-Kiosk")]) -> Response:
    """Signale ce que Chromium affiche actuellement."""
    if kiosk_header != "1":
        raise DomainError(403, "En-tête de kiosque invalide.")
    item = request.app.state.catalog.get_media(report.media_id) if report.media_id is not None else None
    request.app.state.screen_report = (
        time.monotonic(),
        ScreenStatus(media=media_item(item) if item else None, status=report.status, blackout=report.blackout),
    )
    return Response(status_code=204)


@router.websocket("/events")
async def events(websocket: WebSocket) -> None:
    if not same_origin(websocket):
        await websocket.close(code=1008)
        return
    await websocket.app.state.events.stream(websocket)


@router.websocket("/kiosk/events")
async def kiosk_events(websocket: WebSocket) -> None:
    if not is_local_kiosk(websocket):
        await websocket.close(code=1008)
        return
    await websocket.app.state.events.stream(websocket, local=True)


router.include_router(admin)
router.include_router(public_files)
router.include_router(kiosk)

@router.get("/kiosk/fallback", include_in_schema=False, dependencies=[Depends(require_kiosk)])
def fallback_file(request: Request) -> FileResponse:
    path = request.app.state.fallback.path
    if not request.app.state.catalog.is_regular_file(path):
        raise DomainError(404, "Liste de secours indisponible.")
    return FileResponse(path, media_type="application/json", headers={"Cache-Control": "no-store"})


@router.get("/kiosk/local-media/{media_id}.{format}", include_in_schema=False, dependencies=[Depends(require_kiosk)])
def kiosk_local_media(request: Request, media_id: ResourceId, format: Literal["jpg", "png", "webp", "gif", "mp4", "webm"]) -> FileResponse:
    catalog = request.app.state.catalog
    path = catalog.media_path(media_id, format)
    if not catalog.is_regular_file(path):
        raise DomainError(404, "Média local introuvable.")
    return FileResponse(path, media_type=MEDIA_TYPES[format], headers={"X-Content-Type-Options": "nosniff"})
