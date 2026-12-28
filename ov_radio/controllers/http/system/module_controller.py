from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import current_user, require_permission
from ov_radio.controllers.http.base.http_controller import HttpController
from ov_radio.database.sessions import get_session
from ov_radio.models.user import Permission
from ov_radio.modules.loaded_module import LoadedModule
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.module_state_service import ModuleStateService
from ov_radio.services.radios.device_hub import get_device_hub
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.find_worker import get_find_worker
from ov_radio.workers.pipelines.suggest_worker import get_suggest_worker
from ov_radio.workers.system.account_worker import get_account_worker

class ModuleController(HttpController):
    PREFIX: str = "modules"

    async def list_modules(self) -> list[dict[str, Any]]:
        modules = []
        for loaded in get_module_registry().list_loaded_modules():
            modules.append(self.serialize_module(loaded))
        return modules

    async def switch_module(
        self,
        name: str = Body(),
        is_enabled: bool = Body(),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # The module starts or stops at once, which removes its block; one that starts wakes the works that waited for it,
        # and one that stops has no speaker connected any more
        registry = get_module_registry()
        has_started = await registry.switch_module(name, is_enabled, ModuleStateService(session))
        if not is_enabled:
            get_device_hub().forget_module(name)
        await get_download_worker().release_blocked_works()
        get_account_worker().wake_worker()
        if has_started:
            await get_download_worker().unpark_works()
            await get_suggest_worker().unpark_works()
            await get_find_worker().unpark_works()
        return self.serialize_module(registry.modules_by_name[name])

    async def list_texts(self) -> dict[str, dict[str, Any]]:
        return get_module_registry().build_texts_by_locale()

    def serialize_module(self, loaded: LoadedModule) -> dict[str, Any]:
        # Every capability it has, shown as tags, with the source types it downloads and whether it has accounts or takes
        # API keys
        capabilities = []
        source_types = []
        accepts_api_keys = False
        has_accounts = False
        device_fields = []
        if loaded.instance is not None:
            accepts_api_keys = loaded.instance.ACCEPTS_API_KEYS
            has_accounts = len(loaded.instance.ACCOUNTS) > 0
            for capability in ModuleCapability:
                if loaded.instance.has_capability(capability):
                    capabilities.append(capability.value)
            if loaded.instance.has_capability(ModuleCapability.DOWNLOAD_SOURCE):
                source_types = loaded.instance.list_source_types()
            device_fields = loaded.instance.list_device_fields()
        # A module that loaded fine but is switched off says so
        state = loaded.state
        if state == "loaded" and not loaded.is_enabled:
            state = "off"
        module = {
            "name": loaded.name,
            "version": loaded.version,
            "priority": loaded.priority,
            "type": loaded.module_type,
            "state": state,
            "is_enabled": loaded.is_enabled,
            "error": loaded.error,
            "capabilities": capabilities,
            "source_types": source_types,
            "accepts_api_keys": accepts_api_keys,
            "has_accounts": has_accounts,
            "device_fields": device_fields,
        }
        return module

    def build_router(self) -> APIRouter:
        # The texts are for any logged in user; the list and the switches are for who manages the settings
        router = APIRouter(prefix=f"/{self.PREFIX}", tags=[self.PREFIX])
        manage = [Depends(require_permission(Permission.SETTINGS_MANAGE))]
        router.add_api_route("/list", self.list_modules, methods=["QUERY"], name="list", dependencies=manage)
        router.add_api_route("/switch", self.switch_module, methods=["POST"], name="switch", dependencies=manage)
        logged_in = [Depends(current_user)]
        router.add_api_route("/texts", self.list_texts, methods=["QUERY"], name="texts", dependencies=logged_in)
        return router
