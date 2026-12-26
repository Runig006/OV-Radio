from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import current_user, require_permission
from ov_radio.controllers.http.base.mergeable_crud_controller import MergeableCrudController
from ov_radio.database.sessions import get_session
from ov_radio.models.user import Permission, User
from ov_radio.modules.songs import ghost_finder
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.artist_service import ArtistService


class ArtistController(MergeableCrudController):
    PREFIX: str = "artists"
    SERVICE_CLASS: type[BasicCrudService] = ArtistService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_EDIT

    SAVE_FIELDS: frozenset[str] = frozenset({
        "name",
        "aliases",
        "external_ids",
    })

    # The albums of the artist that the modules that know discographies know and the library does not have, one answer
    # per module: {module, albums} or {module, error}. The one the user opens is saved as an album of the library, and
    # its songs are then the ghosts of that album

    async def list_ghost_albums(
        self,
        id: int = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        results = []
        for answer in await ghost_finder.list_ghost_albums(session, id, user.id):
            if "error" in answer:
                results.append(answer)
                continue
            albums = []
            for album in answer["albums"]:
                albums.append(album.to_payload())
            result = {
                "module": answer["module"],
                "albums": albums,
            }
            results.append(result)
        return {"results": results}

    def build_router(self) -> APIRouter:
        router = super().build_router()
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/ghosts", self.list_ghost_albums, methods=["QUERY"], name="ghosts", dependencies=manage)
        return router
