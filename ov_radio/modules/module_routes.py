from collections.abc import Awaitable, Callable

from fastapi import APIRouter, Depends, FastAPI, HTTPException
from fastapi.routing import APIRoute
from starlette.routing import BaseRoute

from ov_radio.modules.module_registry import get_module_registry


def build_module_guard(module_name: str) -> Callable[[], Awaitable[None]]:
    # A route of a module answers 404 while its module does not run, as if it were not there
    async def require_module_running() -> None:
        loaded = get_module_registry().modules_by_name.get(module_name)
        if loaded is None or not loaded.is_running:
            raise HTTPException(status_code=404, detail="Not Found")
    return require_module_running


def add_route_keys(owner_by_key: dict[tuple[str, str], str], routes: list[BaseRoute], owner: str) -> None:
    # Each method and path of the routes, with who has it; one that is already taken stops the start
    for route in routes:
        if not isinstance(route, APIRoute):
            continue
        for method in route.methods:
            key = (method, route.path)
            if key in owner_by_key:
                raise RuntimeError(f"{method} {route.path} of {owner} clashes with the one of {owner_by_key[key]}")
            owner_by_key[key] = owner


def mount_module_routes(app: FastAPI, core_routers: list[APIRouter]) -> None:
    # The routers of every loaded module, at the root of the app; a module whose routers fail is marked as failed
    registry = get_module_registry()
    owner_by_key: dict[tuple[str, str], str] = {}
    for router in core_routers:
        add_route_keys(owner_by_key, router.routes, "the core")
    for loaded in registry.list_loaded_modules():
        if loaded.instance is None:
            continue
        try:
            routers: list[APIRouter] = loaded.instance.build_routers()
        except Exception as error:
            registry.mark_module_failed(loaded, "build its routes", error)
            continue
        for router in routers:
            add_route_keys(owner_by_key, router.routes, f"module {loaded.name}")
            app.include_router(router, dependencies=[Depends(build_module_guard(loaded.name))])
