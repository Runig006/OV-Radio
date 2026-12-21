from pathlib import PurePosixPath
from typing import Literal

from fastapi import APIRouter, Depends, Response
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.http_controller import HttpController
from ov_radio.database import get_session
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.user import Permission
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.files.backend_builder import get_file_service

# The name of a picture is its sha1, so the answer never changes for the same URL
PICTURE_CACHE_CONTROL = "private, max-age=31536000, immutable"


class ImageController(HttpController):
    # Pictures of the albums and artists; the file name is the last segment of their ref
    PREFIX: str = "images"

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.LIBRARY_VIEW))],
        )
        router.add_api_route("/{kind}/{row_id}/{file_name}", self.read_picture, methods=["GET"], name="picture")
        return router

    async def read_picture(
        self,
        kind: Literal["artists", "albums"],
        row_id: int,
        file_name: str,
        session: AsyncSession = Depends(get_session),
    ) -> Response:
        # 404 (LookupError) when the row, its picture or the file does not exist
        file_service = get_file_service()
        ref = await self.find_picture_ref(session, kind, row_id)
        if ref is None:
            raise NotFoundError(f"No picture for {kind} {row_id}")

        _, key = file_service.split_ref(ref)
        if PurePosixPath(key).name != file_name:
            raise NotFoundError(f"No picture {file_name} for {kind} {row_id}")
        if not await file_service.exists(ref):
            raise NotFoundError(f"The picture {ref} does not exist")

        # The database is not needed while the file is read
        await session.commit()
        content = await file_service.read_bytes(ref)
        headers = {"Cache-Control": PICTURE_CACHE_CONTROL}
        return Response(content=content, media_type="image/webp", headers=headers)

    async def find_picture_ref(self, session: AsyncSession, kind: Literal["artists", "albums"], row_id: int) -> str | None:
        # Ref of the picture of the row, None when there is no row or it has no picture
        if kind == "artists":
            artists = await ArtistService(session).find_by_ids([row_id])
            if not artists:
                return None
            return artists[0].image

        albums = await AlbumService(session).find_by_ids([row_id])
        if not albums:
            return None
        return albums[0].cover
