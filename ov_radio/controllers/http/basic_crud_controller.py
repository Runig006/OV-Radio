from typing import Any, Literal

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.http_controller import HttpController
from ov_radio.controllers.serializer import serialize_model
from ov_radio.database import get_session
from ov_radio.models.base import Entity
from ov_radio.models.user import Permission
from ov_radio.services.crud.basic_crud_service import BasicCrudService

MAXIMUM_PAGE_SIZE = 500


class BasicCrudController(HttpController):
    PREFIX: str = ""
    SERVICE_CLASS: type[BasicCrudService]

    # Permission of the QUERY routes (scroll, find) and of the ones that change data (save, delete)
    VIEW_PERMISSION: Permission
    MANAGE_PERMISSION: Permission

    # region Endpoints

    async def scroll_models(
        self,
        search: str = Body(default="", embed=True),
        filters: dict[str, Any] = Body(default_factory=dict, embed=True),
        sort: str | None = Body(default=None, embed=True),
        direction: Literal["asc", "desc"] = Body(default="asc", embed=True),
        cursor: str | None = Body(default=None, embed=True),
        limit: int = Body(default=50, ge=1, le=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        service = self.SERVICE_CLASS(session)
        models, next_cursor, total = await service.list_models(search, filters, sort, direction, cursor, limit)
        return {"items": self.serialize_models(models), "next_cursor": next_cursor, "total": total}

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
        models = await service.save(items)
        return self.serialize_models(models)

    async def delete_models(
        self,
        ids: list[int] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        service = self.SERVICE_CLASS(session)
        await service.delete(ids)

    # endregion

    # region Serialization

    def serialize_model(self, model: Entity) -> dict[str, Any]:
        return serialize_model(model)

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
        router.add_api_route("/scroll", self.scroll_models, methods=["QUERY"], name="scroll", dependencies=view)
        router.add_api_route("/find", self.find_models, methods=["QUERY"], name="find", dependencies=view)
        router.add_api_route("/save", self.save_models, methods=["POST"], name="save", dependencies=manage)
        router.add_api_route("/delete", self.delete_models, methods=["DELETE"], status_code=204, name="delete", dependencies=manage)
        return router

    # endregion
