from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.base.basic_crud_controller import BasicCrudController, check_page_size
from ov_radio.database.sessions import get_session


class MergeableCrudController(BasicCrudController):
    # The CRUD of a table whose rows can be merged and looked for duplicates: /merge and /duplicates besides the rest.
    # Its SERVICE_CLASS is a MergeableCrudService

    # region Endpoints

    async def merge_models(
        self,
        into: int = Body(embed=True),
        ids: list[int] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # {into, ids}: every row of ids goes into the one of into; the answer is that row as it is now
        service = self.SERVICE_CLASS(session)
        await service.merge(into, ids)
        models = await service.find_by_ids([into])
        return self.serialize_model(models[0])

    async def list_duplicates(
        self,
        page: dict[str, Any] = Body(default_factory=dict, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, Any]:
        # {page: {offset, limit}}, optional; the answer has items, each {first, second}, and total
        check_page_size(page)
        service = self.SERVICE_CLASS(session)
        result = await service.list_duplicates(page)
        items = []
        for item in result["items"]:
            items.append({
                "first": self.serialize_model(item["first"]),
                "second": self.serialize_model(item["second"]),
            })
        return {
            "items": items,
            "total": result["total"],
        }

    # endregion

    # region Router

    def build_router(self) -> APIRouter:
        router = super().build_router()
        view = [Depends(require_permission(self.VIEW_PERMISSION))]
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/merge", self.merge_models, methods=["POST"], name="merge", dependencies=manage)
        router.add_api_route("/duplicates", self.list_duplicates, methods=["QUERY"], name="duplicates", dependencies=view)
        return router

    # endregion
