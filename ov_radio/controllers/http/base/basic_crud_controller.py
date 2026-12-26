from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.base.http_controller import HttpController
from ov_radio.controllers.serializer import serialize_model
from ov_radio.database.sessions import get_session
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.database.base import Entity
from ov_radio.models.user import Permission
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.basic_crud_service import BasicCrudService

MAXIMUM_PAGE_SIZE = 500

# The keys of a page that say how many rows it has
PAGE_SIZE_KEYS = ("limit", "per_page")


def check_page_size(page: dict[str, Any]) -> None:
    for key in PAGE_SIZE_KEYS:
        if key in page and isinstance(page[key], int) and page[key] > MAXIMUM_PAGE_SIZE:
            raise InvalidInputError(f"Page '{key}' is at most {MAXIMUM_PAGE_SIZE}")


class BasicCrudController(HttpController):
    PREFIX: str = ""
    SERVICE_CLASS: type[BasicCrudService]

    # Permission of the QUERY routes (scroll, find) and of the ones that change data (save, delete)
    VIEW_PERMISSION: Permission
    MANAGE_PERMISSION: Permission

    # The fields /save takes besides id, relations included; any other is a 422, so the columns the app keeps itself
    # (file, file_status, md5...) never come from outside
    SAVE_FIELDS: frozenset[str]

    # region Endpoints

    async def list_models(
        self,
        list_filter: dict[str, Any] = Body(default_factory=dict, alias="filter", embed=True),
        page: dict[str, Any] = Body(default_factory=dict, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # {filter: {search, filters, sort, direction}, page: {cursor, limit} | {offset, limit} | {page, per_page}}, both
        # optional; the answer has items and total, plus next_cursor, or page and last_page
        check_page_size(page)
        service = self.SERVICE_CLASS(session)
        result = await service.list_models(list_filter, page)
        result["items"] = self.serialize_models(result["items"])
        return result

    async def find_models(
        self,
        ids: list[int] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, Any]]:
        service = self.SERVICE_CLASS(session)
        models = await service.find_by_ids(ids)
        missing_ids = []
        for requested_id in ids:
            found = False
            for model in models:
                if model.id == requested_id:
                    found = True
                    break
            if not found:
                missing_ids.append(requested_id)
        if missing_ids:
            raise HTTPException(status_code=404, detail=f"{self.PREFIX} {missing_ids} do not exist")
        return self.serialize_models(models)

    async def save_models(
        self,
        items: list[dict[str, Any]] = Body(),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, Any]]:
        service = self.SERVICE_CLASS(session)
        for item in items:
            self.check_save_fields(item)
            self.translate_external_ids(item)
        models = await service.save(items)
        return self.serialize_models(models)

    async def delete_models(
        self,
        ids: list[int] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        service = self.SERVICE_CLASS(session)
        await service.delete(ids)

    def check_save_fields(self, item: dict[str, Any]) -> None:
        for key in item:
            if key != "id" and key not in self.SAVE_FIELDS:
                raise InvalidInputError(f"'{key}' cannot be saved in {self.PREFIX}")

    # endregion

    # region Serialization

    def serialize_model(self, model: Entity) -> dict[str, Any]:
        values = serialize_model(model)
        if "external_ids" in values:
            self.add_external_id_values(values["external_ids"])
        return values

    def add_external_id_values(self, external_ids: list[dict[str, Any]]) -> None:
        # Each row tells whether it can be edited, and then its fields and link; the others are shown as they are
        registry = get_module_registry()
        for external_id in external_ids:
            provider = external_id["provider"]
            key_type = external_id["key_type"]
            external_id["editable"] = registry.has_external_key_for_entity(provider, key_type, self.PREFIX)
            external_id["values"] = None
            external_id["url"] = None
            if external_id["editable"]:
                values = registry.read_external_id(provider, key_type, external_id["external_id"])
                external_id["values"] = values
                external_id["url"] = registry.find_external_key(provider).build_external_url(key_type, values)

    def translate_external_ids(self, item: dict[str, Any]) -> None:
        # A row that carries values instead of external_id is built by the module that declares its provider
        registry = get_module_registry()
        for external_id in item.get("external_ids", []):
            values = external_id.pop("values", None)
            external_id.pop("url", None)
            external_id.pop("editable", None)
            if values is None:
                continue
            provider = external_id["provider"]
            key_type = external_id["key_type"]
            if not registry.has_external_key_for_entity(provider, key_type, self.PREFIX):
                raise InvalidInputError(f"No module declares {provider} ids of the type {key_type} for {self.PREFIX}")
            external_id["external_id"] = registry.build_external_id(provider, key_type, values)

    def serialize_models(self, models: list[Entity]) -> list[dict[str, Any]]:
        result = []
        for model in models:
            result.append(self.serialize_model(model))
        return result

    # endregion

    # region Router

    def build_router(self) -> APIRouter:
        router = APIRouter(prefix=f"/{self.PREFIX}", tags=[self.PREFIX])
        view = [Depends(require_permission(self.VIEW_PERMISSION))]
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/list", self.list_models, methods=["QUERY"], name="list", dependencies=view)
        router.add_api_route("/find", self.find_models, methods=["QUERY"], name="find", dependencies=view)
        router.add_api_route("/save", self.save_models, methods=["POST"], name="save", dependencies=manage)
        router.add_api_route("/delete", self.delete_models, methods=["DELETE"], status_code=204, name="delete", dependencies=manage)
        return router

    # endregion
