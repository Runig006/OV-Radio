from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import current_user, require_permission
from ov_radio.controllers.http.base.mergeable_crud_controller import MergeableCrudController
from ov_radio.database.sessions import get_session
from ov_radio.models.user import Permission, User
from ov_radio.modules.songs import ghost_finder
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.album_service import AlbumService


class AlbumController(MergeableCrudController):
    PREFIX: str = "albums"
    SERVICE_CLASS: type[BasicCrudService] = AlbumService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_EDIT

    SAVE_FIELDS: frozenset[str] = frozenset({
        "name",
        "aliases",
        "year",
        "artist_ids",
        "external_ids",
    })

    # The songs of an album of the library that the modules that know discographies know and the library does not have,
    # one answer per module: {module, songs} or {module, error}, each song a hint to search as it came

    async def list_ghost_songs(
        self,
        id: int = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        results = []
        for answer in await ghost_finder.list_ghost_songs(session, id, user.id):
            if "error" in answer:
                results.append(answer)
                continue
            songs = []
            for song in answer["songs"]:
                songs.append(song.to_payload())
            result = {
                "module": answer["module"],
                "songs": songs,
            }
            results.append(result)
        return {"results": results}

    def build_router(self) -> APIRouter:
        router = super().build_router()
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/ghosts", self.list_ghost_songs, methods=["QUERY"], name="ghosts", dependencies=manage)
        return router
