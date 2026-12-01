import asyncio
import errno
import logging
import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from picarousel import __version__
from picarousel.administration import APIKeys, LocalSystem
from picarousel.api import router
from picarousel.catalog import Catalog
from picarousel.config import UPLOAD_OVERHEAD, Settings
from picarousel.errors import DomainError
from picarousel.events import Events
from picarousel.media import MediaLibrary
from picarousel.playback import Playback
from picarousel.resilience import ClockTrust, Fallback


WEB_DIR = Path(__file__).parent / "web"
logger = logging.getLogger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings if settings is not None else Settings.from_environment()
    catalog = Catalog(settings.data_dir)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        with catalog.exclusive(settings.runtime_dir):
            app.state.catalog = catalog
            app.state.settings = settings
            app.state.library = MediaLibrary(catalog, settings)
            app.state.clock = ClockTrust(catalog.data_dir)
            app.state.playback = Playback(catalog, clock_trusted=app.state.clock.trusted)
            app.state.fallback = Fallback(app.state.playback)
            app.state.events = Events()
            app.state.upload_lock = asyncio.Lock()
            app.state.api_keys = APIKeys(catalog)
            app.state.system = LocalSystem(settings)
            app.state.screen_report = None

            def sync_wifi_qr() -> bool:
                system = app.state.system
                try:
                    payload = system.wifi_connection_payload(confirmed=True)
                except DomainError:
                    return False
                try:
                    return payload is not None and app.state.library.sync_wifi_qr(
                        payload, system.encode_qr, app.state.playback,
                    )
                except (DomainError, OSError, sqlite3.Error):
                    logger.warning("Le QR Wi-Fi du carrousel n’a pas pu être synchronisé.")
                    return False

            app.state.sync_wifi_qr = sync_wifi_qr

            def initialize() -> bool:
                try:
                    catalog.initialize()
                    sync_wifi_qr()
                    app.state.fallback.publish()
                except (OSError, sqlite3.Error) as error:
                    logger.warning("Catalogue indisponible au démarrage (%s).", error)
                    return False
                return True

            stopping = asyncio.Event()

            async def recover_catalog() -> None:
                while not stopping.is_set():
                    try:
                        await asyncio.wait_for(stopping.wait(), timeout=20)
                    except TimeoutError:
                        try:
                            async with app.state.upload_lock:
                                recovered = await asyncio.to_thread(initialize)
                            if recovered:
                                app.state.events.changed()
                                return
                        except RuntimeError as error:
                            logger.error("La récupération du catalogue nécessite une intervention (%s).", error)
                            return

            recovery = None if initialize() else asyncio.create_task(recover_catalog())
            try:
                yield
            finally:
                if recovery is not None:
                    stopping.set()
                    await recovery

    app = FastAPI(
        title="PiCarousel",
        description="API locale de gestion des médias, des playlists et du lecteur PiCarousel.",
        version=__version__,
        docs_url=None,
        redoc_url=None,
        telemetry={"auto_configure": False, "tracing": False, "metrics": False, "logs": False},
        max_body_size=settings.max_batch_bytes + UPLOAD_OVERHEAD,
        lifespan=lifespan,
    )
    app.include_router(router)
    app.mount("/assets", StaticFiles(directory=WEB_DIR / "assets"), name="assets")

    @app.exception_handler(DomainError)
    async def domain_error(request: Request, error: DomainError) -> JSONResponse:
        return JSONResponse({"detail": error.detail}, status_code=error.status,
                            headers={"Cache-Control": "no-store"})

    @app.exception_handler(sqlite3.DatabaseError)
    async def database_error(request: Request, error: sqlite3.DatabaseError) -> JSONResponse:
        logger.warning("Échec d’une opération SQLite (%s).", error)
        code = getattr(error, "sqlite_errorcode", 0) & 255
        if code == sqlite3.SQLITE_FULL:
            return await domain_error(request, DomainError(507, "Espace disque insuffisant."))
        if code == sqlite3.SQLITE_READONLY:
            return await domain_error(request, DomainError(503, "Le catalogue est en lecture seule."))
        return await domain_error(request, DomainError(503, "Catalogue indisponible."))

    @app.exception_handler(OSError)
    async def filesystem_error(request: Request, error: OSError) -> JSONResponse:
        if error.errno in (errno.ENOSPC, errno.EDQUOT):
            return await domain_error(request, DomainError(507, "Espace disque insuffisant."))
        if error.errno == errno.EROFS:
            return await domain_error(request, DomainError(503, "Le stockage est en lecture seule."))
        logger.warning("Erreur du stockage (%s).", error)
        return await domain_error(request, DomainError(503, "Stockage local indisponible."))

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, error: RequestValidationError) -> JSONResponse:
        # Le formulaire réseau contient un secret. Ne jamais le renvoyer en cas de saisie invalide.
        details = [{field: item[field] for field in ("loc", "msg", "type")} for item in error.errors()]
        return JSONResponse({"detail": details}, status_code=422, headers={"Cache-Control": "no-store"})

    def page(name: str, *, directives: str = "") -> FileResponse:
        return FileResponse(WEB_DIR / name, headers={
            "Cache-Control": "no-store",
            "Content-Security-Policy": ("default-src 'self'; base-uri 'none'; frame-ancestors 'none'; "
                                        "form-action 'self'; object-src 'none'; " + directives),
            "Referrer-Policy": "no-referrer",
            "X-Content-Type-Options": "nosniff",
        })

    @app.get("/", include_in_schema=False)
    def admin() -> FileResponse:
        return page("admin.html", directives="img-src 'self' blob:")

    @app.get("/admin-worker.js", include_in_schema=False)
    def admin_worker() -> FileResponse:
        return FileResponse(WEB_DIR / "admin-worker.js", media_type="text/javascript",
                            headers={"Cache-Control": "no-cache", "X-Content-Type-Options": "nosniff"})

    @app.get("/admin-offline", include_in_schema=False)
    def admin_offline() -> FileResponse:
        return page("admin-offline.html")

    @app.get("/player", include_in_schema=False)
    def player() -> FileResponse:
        return page("player.html", directives="connect-src 'self' http://127.0.0.1:* ws://127.0.0.1:*")

    @app.get("/docs", include_in_schema=False)
    def documentation() -> FileResponse:
        return page("docs.html")

    @app.get("/swagger", include_in_schema=False)
    def swagger() -> FileResponse:
        return page("swagger.html", directives="img-src 'self' data:; style-src 'self' 'unsafe-inline'")

    return app


app = create_app()

