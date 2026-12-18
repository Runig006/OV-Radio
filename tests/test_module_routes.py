from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import unittest
from pathlib import Path

import httpx
from fastapi import APIRouter, FastAPI

from ov_radio.modules.module import Module
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.module_routes import mount_module_routes
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.testing.module_folders import TESTS_FOLDER

MODULES_DIR = Path("modules")

# Only the core reads the keys: a module finds the user of a key through self.api_keys
FORBIDDEN_IMPORT = "api_key_service"


async def answer_hello() -> dict[str, str]:
    return {
        "hello": "world",
    }


class RoutedModule(Module):
    def __init__(self, path: str) -> None:
        self.path = path

    def build_routers(self) -> list[APIRouter]:
        router = APIRouter()
        router.add_api_route(self.path, answer_hello, methods=["GET"])
        return [router]


def build_core_router() -> APIRouter:
    router = APIRouter()
    router.add_api_route("/songs/list", answer_hello, methods=["GET"])
    return router


class TestModuleRoutes(DatabaseTestCase):

    async def test_a_route_answers_only_while_its_module_runs(self) -> None:
        loaded = self.add_module("hello", RoutedModule("/hello"))
        app = FastAPI()
        mount_module_routes(app, [build_core_router()])
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            self.assertEqual((await client.get("/hello")).status_code, 404)
            await get_module_registry().start_module(loaded)
            response = await client.get("/hello")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["hello"], "world")

    async def test_a_route_of_the_core_cannot_be_taken(self) -> None:
        self.add_module("thief", RoutedModule("/songs/list"))
        with self.assertRaisesRegex(RuntimeError, "module thief clashes with the one of the core"):
            mount_module_routes(FastAPI(), [build_core_router()])

    async def test_two_modules_cannot_share_a_route(self) -> None:
        self.add_module("first", RoutedModule("/same"))
        self.add_module("second", RoutedModule("/same"))
        with self.assertRaisesRegex(RuntimeError, "clashes with the one of module"):
            mount_module_routes(FastAPI(), [build_core_router()])

    def test_no_module_reads_the_keys_itself(self) -> None:
        # The tests of a module make keys like the core does; the code of the module never touches them
        offenders = []
        for path in sorted(MODULES_DIR.rglob("*.py")):
            if TESTS_FOLDER in path.parts:
                continue
            if FORBIDDEN_IMPORT in path.read_text(encoding="utf-8"):
                offenders.append(path.as_posix())
        self.assertEqual(offenders, [])


if __name__ == "__main__":
    unittest.main()
