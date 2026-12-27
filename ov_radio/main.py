import asyncio
import logging
from collections.abc import AsyncIterator, Coroutine
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from sqlalchemy.exc import IntegrityError

from ov_radio.config import get_settings
from ov_radio.controllers.auth import current_user
from ov_radio.controllers.http import find_http_controllers
from ov_radio.controllers.ws.ws_controller import WsController
from ov_radio.database.sessions import session_factory
from ov_radio.errors.forbidden_error import ForbiddenError
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.module_routes import mount_module_routes
from ov_radio.services.crud.module_state_service import ModuleStateService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.logs.log_writer import LogWriter
from ov_radio.services.logs.party_token_mask import PartyTokenMask
from ov_radio.services.logs.work_log_tracker import get_work_log_tracker
from ov_radio.services.radios.device_hub import get_device_hub
from ov_radio.services.radios.radio_player import get_radio_player
from ov_radio.workers.pipelines.discover_worker import get_discover_worker
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.find_worker import get_find_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker
from ov_radio.workers.pipelines.suggest_worker import get_suggest_worker
from ov_radio.workers.system.account_worker import get_account_worker
from ov_radio.workers.system.cleaner_worker import get_cleaner_worker
from ov_radio.workers.system.file_placement_worker import get_file_placement_worker


logger = logging.getLogger(__name__)

# What a 409 says: the text of the database names its tables and keys, so it stays in the log
CONFLICT_TEXT = "The change conflicts with data already saved"


# Only the errors raised for the caller have a status of their own; any other one is a bug, a 500 with its trace in the log

async def handle_not_found(request: Request, exception: NotFoundError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exception)})


async def handle_invalid_input(request: Request, exception: InvalidInputError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exception)})


async def handle_forbidden(request: Request, exception: ForbiddenError) -> JSONResponse:
    return JSONResponse(status_code=403, content={"detail": str(exception)})


async def handle_integrity_error(request: Request, exception: IntegrityError) -> JSONResponse:
    logger.warning("%s %s conflicts with the database: %s", request.method, request.url.path, exception.orig)
    return JSONResponse(status_code=409, content={"detail": CONFLICT_TEXT})


def log_worker_end(task: asyncio.Task) -> None:
    # The workers run for the whole life of the app: one that ends before it, other than by the cancel of the shutdown,
    # is a bug, and the app goes on serving without it
    if task.cancelled():
        return
    error = task.exception()
    logger.critical("Worker %s ended while the app runs", task.get_name(), exc_info=error)


def start_worker(name: str, worker: Coroutine[Any, Any, None]) -> asyncio.Task:
    task = asyncio.create_task(worker, name=name)
    task.add_done_callback(log_worker_end)
    return task


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # The log file comes first, so that everything that follows is logged, and goes last. It starts with the
    # defaults: its settings live in the database.
    settings = get_settings()
    log_writer = LogWriter(Path(settings.logs_dir))
    log_writer.start()
    work_log_tracker = get_work_log_tracker()
    work_log_tracker.start()
    try:
        # The modules were loaded with the app, for their routes; their settings are registered, then they start
        registry = get_module_registry()
        download_worker = get_download_worker()
        meta_worker = get_meta_worker()
        discover_worker = get_discover_worker()
        suggest_worker = get_suggest_worker()
        find_worker = get_find_worker()
        cleaner_worker = get_cleaner_worker()
        account_worker = get_account_worker()
        # The speakers are synced with the state the player gives; the modules report them from their start on
        player = get_radio_player()
        get_device_hub().set_state_reader(player.find_states, player.clock_offset)
        for loaded in registry.list_loaded_modules():
            log_writer.add_module_log(loaded.name)
        async with session_factory() as session:
            setting_service = SettingService(session)
            await log_writer.register_settings(setting_service)
            await download_worker.register_download_settings(setting_service)
            await meta_worker.register_meta_settings(setting_service)
            await discover_worker.register_discover_settings(setting_service)
            await suggest_worker.register_suggest_settings(setting_service)
            await find_worker.register_find_settings(setting_service)
            await cleaner_worker.register_settings(setting_service)
            await registry.register_modules_settings(setting_service)
            log_writer.configure(await setting_service.get_value("logs.level"), await setting_service.get_value("logs.keep_days"))
            await registry.start_modules(ModuleStateService(session))

        # Songs left DOWNLOADING by a previous run fail (or keep their old file), every playlist source gets its work and
        # the parked works look again at their module
        await download_worker.clean_downloading_songs(skip_active=False)
        await download_worker.seed_source_works()
        await download_worker.unpark_works()
        await suggest_worker.unpark_works()
        await find_worker.unpark_works()

        # File placement, the cleaner, the accounts, downloads, meta, discover, suggest and find run as tasks for the
        # whole life of the app
        tasks = [
            start_worker("file placement", get_file_placement_worker().run()),
            start_worker("cleaner", cleaner_worker.run()),
            start_worker("accounts", account_worker.run()),
            start_worker("downloads", download_worker.run_worker()),
            start_worker("meta", meta_worker.run_worker()),
            start_worker("discover", discover_worker.run_worker()),
            start_worker("suggest", suggest_worker.run_worker()),
            start_worker("find", find_worker.run_worker()),
        ]
        try:
            yield
        finally:
            for task in tasks:
                task.cancel()
            get_radio_player().cancel_timers()
            get_device_hub().cancel_sync()
            # A worker that had ended already was logged then
            await asyncio.gather(*tasks, return_exceptions=True)
            await registry.stop_modules()
    finally:
        work_log_tracker.stop()
        log_writer.stop()


def create_app() -> FastAPI:
    app = FastAPI(title="OV-Radio", lifespan=lifespan)
    # The access log of uvicorn writes the path of every request, and the one of a party has its token in it
    logging.getLogger("uvicorn.access").addFilter(PartyTokenMask())
    # The core answers under /api; the root is for the routes of the modules and the web app
    api_router = APIRouter(prefix="/api")
    for controller_class in find_http_controllers():
        controller = controller_class()
        router = controller.build_router()
        # Every route needs a session, but the ones of a public controller
        if controller.PUBLIC:
            api_router.include_router(router)
        else:
            api_router.include_router(router, dependencies=[Depends(current_user)])
    # The socket checks the session itself: the guard of the routes needs a Request
    api_router.include_router(WsController().build_router())
    app.include_router(api_router)
    # The modules are loaded here and not when the app starts, because their routes have to be in the app before it
    # starts serving
    settings = get_settings()
    get_module_registry().load_modules(Path(settings.modules_dir))
    mount_module_routes(app, [api_router])
    # The web app goes last: it takes every path nobody else answers
    if settings.frontend_dir is not None:
        app.mount("/", StaticFiles(directory=settings.frontend_dir, html=True), name="frontend")
    app.add_exception_handler(NotFoundError, handle_not_found)
    app.add_exception_handler(InvalidInputError, handle_invalid_input)
    app.add_exception_handler(ForbiddenError, handle_forbidden)
    app.add_exception_handler(IntegrityError, handle_integrity_error)
    return app


app = create_app()
