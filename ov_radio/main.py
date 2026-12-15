import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from ov_radio.controllers.http import find_http_controllers
from ov_radio.workers.file_placement_worker import make_file_placement_worker


async def handle_missing_model(request: Request, exception: LookupError) -> JSONResponse:
    return JSONResponse(status_code=404, content={"detail": str(exception)})


async def handle_invalid_field(request: Request, exception: ValueError) -> JSONResponse:
    return JSONResponse(status_code=422, content={"detail": str(exception)})


async def handle_integrity_error(request: Request, exception: IntegrityError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exception.orig)})


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    # File placement worker runs as a task for the whole life of the app
    worker = make_file_placement_worker()
    task = asyncio.create_task(worker.run())
    try:
        yield
    finally:
        task.cancel()
        try:
            await task
        except asyncio.CancelledError:
            pass


def create_app() -> FastAPI:
    app = FastAPI(title="OV-Radio", lifespan=lifespan)
    for controller_class in find_http_controllers():
        controller = controller_class()
        app.include_router(controller.build_router())
    app.add_exception_handler(LookupError, handle_missing_model)
    app.add_exception_handler(ValueError, handle_invalid_field)
    app.add_exception_handler(IntegrityError, handle_integrity_error)
    return app


app = create_app()
