import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from ov_radio.config import get_settings
from ov_radio.controllers.auth import current_user
from ov_radio.controllers.http import find_http_controllers
from ov_radio.controllers.ws.ws_controller import WsController
from ov_radio.database import worker_session_factory
from ov_radio.logs.log_files import LogFiles
from ov_radio.modules.base.loader import get_module_registry
from ov_radio.modules.base.settings_store import read_setting, seed_default_settings
from ov_radio.services.default_admin import seed_default_admin
from ov_radio.workers.file_placement_worker import make_file_placement_worker
from ov_radio.workers.playlist_syncer import make_playlist_syncer
from ov_radio.workers.sync_worker import make_sync_worker


async def handle_missing_model(request: Request, exception: LookupError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exception)})


async def handle_invalid_field(request: Request, exception: ValueError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exception)})


async def handle_integrity_error(request: Request, exception: IntegrityError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exception.orig)})


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # The log files come first, so that everything that follows is logged, and go last. They start with the
    # defaults: their settings live in the database.
    settings = get_settings()
    log_files = LogFiles(Path(settings.logs_dir), LogFiles.find_module_names(Path(settings.plugins_dir)))
    log_files.start()
    try:
        # Modules are loaded before anything uses them, their settings get their defaults
        registry = get_module_registry()
        async with worker_session_factory() as session:
            await seed_default_settings(session)
            await seed_default_admin(session)
            log_files.configure(await read_setting(session, "logs.level"), await read_setting(session, "logs.keep_days"))
        await registry.start_modules()

        # File placement, sync and playlist syncer run as tasks for the whole life of the app
        tasks = [
            asyncio.create_task(make_file_placement_worker().run()),
            asyncio.create_task(make_sync_worker().run()),
            asyncio.create_task(make_playlist_syncer().run()),
        ]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            for task in tasks:
                try:
                    await task
                except asyncio.CancelledError:
                    pass
            await registry.stop_modules()
            await registry.close()
    finally:
        log_files.stop()


def create_app() -> FastAPI:
    app = FastAPI(title="OV-Radio", lifespan=lifespan)
    for controller_class in find_http_controllers():
        controller = controller_class()
        # Every route needs a session, but the ones of a public controller
        if controller.PUBLIC:
            app.include_router(controller.build_router())
        else:
            app.include_router(controller.build_router(), dependencies=[Depends(current_user)])
    # The socket checks the session itself: the guard of the routes needs a Request
    app.include_router(WsController().build_router())
    app.add_exception_handler(LookupError, handle_missing_model)
    app.add_exception_handler(ValueError, handle_invalid_field)
    app.add_exception_handler(IntegrityError, handle_integrity_error)
    return app


app = create_app()
