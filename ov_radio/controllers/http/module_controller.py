from pathlib import Path
from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.config import get_settings
from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.http_controller import HttpController
from ov_radio.database import get_session
from ov_radio.logs.log_reader import LogReader
from ov_radio.models.user import Permission
from ov_radio.modules.base.loaded_module import LoadedModule
from ov_radio.modules.base.loader import get_module_registry
from ov_radio.modules.base.module_error import ModuleError
from ov_radio.modules.base.setting_definition import SettingDefinition
from ov_radio.modules.base.settings_definitions import CORE_SETTING_DEFINITIONS, get_core_translations
from ov_radio.modules.base.settings_store import read_module_settings, read_setting


class ModuleController(HttpController):
    PREFIX: str = "modules"

    # region Serialization

    def serialize_definitions(self, definitions: list[SettingDefinition]) -> list[dict[str, Any]]:
        result = []
        for definition in definitions:
            result.append(definition.serialize())
        return result

    def serialize_capabilities(self, module: LoadedModule) -> list[dict[str, str]]:
        # What the module registered: a downloader per source type, a metadata entry per provider name
        registry = get_module_registry()
        capabilities: list[dict[str, str]] = []
        for downloader in registry.list_module_downloaders(module.name):
            capabilities.append({"kind": "downloader", "name": downloader.TYPE})
        for provider in registry.list_module_providers(module.name):
            for provider_name in provider.PROVIDERS:
                capabilities.append({"kind": "metadata", "name": provider_name})
        return capabilities

    def serialize_module(self, module: LoadedModule, enabled: bool, reader: LogReader) -> dict[str, Any]:
        # A module that is not loaded has no capabilities, one whose manifest could not be read has no version or settings either.
        # problems_24h are the warnings and errors its log got in the last 24 hours.
        problems = reader.count_problems_last_day(module.name)
        values: dict[str, Any] = {
            "name": module.name,
            "version": None,
            "state": module.state,
            "error": module.error,
            "enabled": enabled,
            "capabilities": self.serialize_capabilities(module),
            "settings": [],
            "translations": module.translations,
            "problems_24h": {"warnings": problems.warnings, "errors": problems.errors},
        }
        if module.manifest is None:
            return values

        values["version"] = module.manifest.version
        prefix = f"modules.{module.name}."
        full_definitions = []
        for definition in module.manifest.settings:
            full_definitions.append(definition.with_prefix(prefix))
        values["settings"] = self.serialize_definitions(full_definitions)
        return values

    # endregion

    # region Endpoints

    async def list_modules(self, session: AsyncSession = Depends(get_session)) -> list[dict[str, Any]]:
        modules = []
        reader = LogReader(Path(get_settings().logs_dir))
        for module in get_module_registry().list_modules():
            enabled = await read_setting(session, f"modules.{module.name}.enabled")
            modules.append(self.serialize_module(module, enabled is True, reader))
        return modules

    async def get_core(self) -> dict[str, Any]:
        return {
            "settings": self.serialize_definitions(list(CORE_SETTING_DEFINITIONS)),
            "translations": get_core_translations(),
        }

    async def check_health(
        self,
        name: str = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        module = get_module_registry().get(name)
        if module is None:
            raise HTTPException(status_code=404, detail=f"Module {name} does not exist")
        if module.state != "loaded":
            raise HTTPException(status_code=409, detail=f"Module {name} is not loaded: {module.state}")

        # A module that fails while checking itself is not healthy; it is not a server error
        settings = await read_module_settings(session, name)
        try:
            health = await module.instance.health(settings)
        except ModuleError as error:
            return {"ok": False, "message": str(error), "version": None}
        return {"ok": health.ok, "message": health.message, "version": health.version}

    # endregion

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.USERS_MANAGE))],
        )
        router.add_api_route("/list", self.list_modules, methods=["QUERY"], name="list")
        router.add_api_route("/core", self.get_core, methods=["QUERY"], name="core")
        router.add_api_route("/health", self.check_health, methods=["QUERY"], name="health")
        return router
