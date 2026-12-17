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
from ov_radio.database import session_factory
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.module_routes import mount_module_routes
from ov_radio.services.crud.module_state_service import ModuleStateService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.logs.log_writer import LogWriter
from ov_radio.workers.system.file_placement_worker import make_file_placement_worker
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker


async def handle_missing_model(request: Request, exception: LookupError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exception)})


async def handle_invalid_field(request: Request, exception: ValueError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exception)})


async def handle_integrity_error(request: Request, exception: IntegrityError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exception.orig)})


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # The log file comes first, so that everything that follows is logged, and goes last. It starts with the
    # defaults: its settings live in the database.
    settings = get_settings()
    log_writer = LogWriter(Path(settings.logs_dir))
    log_writer.start()
    try:
        # The modules were loaded with the app, for their routes; their settings are registered, then they start
        registry = get_module_registry()
        download_worker = get_download_worker()
        meta_worker = get_meta_worker()
        for loaded in registry.list_loaded_modules():
            log_writer.add_module_log(loaded.name)
        async with session_factory() as session:
            setting_service = SettingService(session)
            await log_writer.register_settings(setting_service)
            await download_worker.register_download_settings(setting_service)
            await meta_worker.register_meta_settings(setting_service)
            await registry.register_modules_settings(setting_service)
            log_writer.configure(await setting_service.get_value("logs.level"), await setting_service.get_value("logs.keep_days"))
            await registry.start_modules(ModuleStateService(session))

        # Songs left DOWNLOADING by a previous run fail, every playlist source gets its work and the parked works look
        # again at their module
        await download_worker.clean_downloading_songs(skip_active=False)
        await download_worker.seed_source_works()
        await download_worker.unpark_works()

        # File placement, downloads and meta run as tasks for the whole life of the app
        tasks = [
            asyncio.create_task(make_file_placement_worker().run()),
            asyncio.create_task(download_worker.run_worker()),
            asyncio.create_task(meta_worker.run_worker()),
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
    finally:
        log_writer.stop()


def create_app() -> FastAPI:
    app = FastAPI(title="OV-Radio", lifespan=lifespan)
    core_routers = []
    for controller_class in find_http_controllers():
        controller = controller_class()
        router = controller.build_router()
        core_routers.append(router)
        # Every route needs a session, but the ones of a public controller
        if controller.PUBLIC:
            app.include_router(router)
        else:
            app.include_router(router, dependencies=[Depends(current_user)])
    # The socket checks the session itself: the guard of the routes needs a Request
    ws_router = WsController().build_router()
    core_routers.append(ws_router)
    app.include_router(ws_router)
    # The modules are loaded here and not when the app starts, because their routes have to be in the app before it
    # starts serving
    get_module_registry().load_modules(Path(get_settings().modules_dir))
    mount_module_routes(app, core_routers)
    app.add_exception_handler(LookupError, handle_missing_model)
    app.add_exception_handler(ValueError, handle_invalid_field)
    app.add_exception_handler(IntegrityError, handle_integrity_error)
    return app


app = create_app()
