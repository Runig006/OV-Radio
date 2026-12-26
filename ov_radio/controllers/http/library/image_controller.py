import asyncio
import uuid
from pathlib import Path, PurePosixPath
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import ClientDisconnect

from ov_radio.config import get_settings
from ov_radio.controllers.auth import current_user, require_permission
from ov_radio.controllers.http.base.http_controller import HttpController
from ov_radio.database.sessions import get_session
from ov_radio.errors.forbidden_error import ForbiddenError
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.user import Permission, User
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backend_builder import get_file_service
from ov_radio.services.files.image_saver import ImageSaver

# The name of a picture is its sha1, so the answer never changes for the same URL
PICTURE_CACHE_CONTROL = "private, max-age=31536000, immutable"

# The kinds of rows with a picture, and for each one the service of its rows and the column of its picture
PictureKind = Literal["artists", "albums", "songs", "playlists"]
PICTURE_SERVICES: dict[str, tuple[type[BasicCrudService], str]] = {
    "artists": (ArtistService, "image"),
    "albums": (AlbumService, "cover"),
    "songs": (SongService, "cover"),
    "playlists": (PlaylistService, "cover"),
}

# Suffix of the work file an uploaded picture is received in, before it is converted
UPLOAD_SUFFIX = ".upload"


async def build_picture_response(session: AsyncSession, ref: str) -> Response:
    # The picture of a ref, 404 when its file is not there; the same answer for every route that serves one
    file_service = get_file_service()
    if not await file_service.exists(ref):
        raise NotFoundError(f"The picture {ref} does not exist")

    # The database is not needed while the file is read
    await session.commit()
    content = await file_service.read_bytes(ref)
    headers = {"Cache-Control": PICTURE_CACHE_CONTROL}
    return Response(content=content, media_type="image/webp", headers=headers)


class ImageController(HttpController):
    # Pictures of the albums, artists, songs and playlists; the file name is the last segment of their ref
    PREFIX: str = "images"

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.LIBRARY_VIEW))],
        )
        router.add_api_route("/{kind}/{row_id}/{file_name}", self.read_picture, methods=["GET"], name="picture")
        router.add_api_route("/{kind}/{row_id}", self.put_picture, methods=["PUT"], status_code=204, name="put")
        router.add_api_route(
            "/{kind}/{row_id}", self.remove_picture, methods=["DELETE"], status_code=204, name="remove",
        )
        return router

    # region Endpoints

    async def read_picture(
        self,
        kind: PictureKind,
        row_id: int,
        file_name: str,
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> Response:
        # 404 (LookupError) when the row, its picture or the file does not exist, or the row is a playlist the user
        # cannot see
        file_service = get_file_service()
        await self.check_can_see(session, kind, row_id, user)
        ref = await self.find_picture_ref(session, kind, row_id)
        if ref is None:
            raise NotFoundError(f"No picture for {kind} {row_id}")

        _, key = file_service.split_ref(ref)
        if PurePosixPath(key).name != file_name:
            raise NotFoundError(f"No picture {file_name} for {kind} {row_id}")
        return await build_picture_response(session, ref)

    async def put_picture(
        self,
        kind: PictureKind,
        row_id: int,
        request: Request,
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> None:
        # The body is the picture, in any format FFmpeg reads; it is kept as WebP and the worker puts it in its folder.
        # It takes the place of the one the row has, whoever put it
        await self.check_can_change(session, kind, row_id, user)
        # The database is not needed while the body comes
        await session.commit()
        path = await self.receive_picture(request)
        try:
            service_class, column = PICTURE_SERVICES[kind]
            await ImageSaver(session).put_image(service_class(session), row_id, column, path)
        finally:
            # What the conversion left when it failed half way
            await asyncio.to_thread(path.unlink, missing_ok=True)
            await asyncio.to_thread(path.with_suffix(".webp").unlink, missing_ok=True)

    async def remove_picture(
        self,
        kind: PictureKind,
        row_id: int,
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> None:
        # The row is left without picture; a module that looks for one may bring it back
        await self.check_can_change(session, kind, row_id, user)
        service_class, column = PICTURE_SERVICES[kind]
        await ImageSaver(session).remove_image(service_class(session), row_id, column)

    # endregion

    # region Access

    async def check_can_see(self, session: AsyncSession, kind: PictureKind, row_id: int, user: User) -> None:
        # A private playlist not shared with the user is, for it, one that does not exist
        if kind == "playlists":
            await PlaylistService(session).check_can_see([row_id], user.id)

    async def check_can_change(self, session: AsyncSession, kind: PictureKind, row_id: int, user: User) -> None:
        # The picture of a playlist is changed by its editors, the rest by who edits the library
        if kind == "playlists":
            await PlaylistService(session).check_can_edit([row_id], user.id)
            return
        if not user.can(Permission.LIBRARY_EDIT):
            raise ForbiddenError(f"Missing permission {Permission.LIBRARY_EDIT.value}")

    # endregion

    async def find_picture_ref(self, session: AsyncSession, kind: PictureKind, row_id: int) -> str | None:
        # Ref of the picture of the row, None when there is no row or it has no picture
        service_class, column = PICTURE_SERVICES[kind]
        rows = await service_class(session).find_by_ids([row_id])
        if not rows:
            return None
        return getattr(rows[0], column)

    async def receive_picture(self, request: Request) -> Path:
        # The body in a work file; one bigger than the limit is a 413, an empty one a 422, and neither leaves a file
        max_size = get_settings().picture_max_size_mb * 1024 * 1024
        declared = request.headers.get("Content-Length")
        if declared is not None and declared.isdigit() and int(declared) > max_size:
            raise self.build_too_large_error()

        work_dir = get_file_service().work_dir
        await asyncio.to_thread(work_dir.mkdir, parents=True, exist_ok=True)
        path = work_dir / f"{uuid.uuid4().hex}{UPLOAD_SUFFIX}"
        size = 0
        try:
            async for chunk in request.stream():
                size = size + len(chunk)
                if size > max_size:
                    raise self.build_too_large_error()
                await asyncio.to_thread(self.append_bytes, path, chunk)
            if size == 0:
                raise InvalidInputError("The picture is empty")
        except ClientDisconnect as error:
            await asyncio.to_thread(path.unlink, missing_ok=True)
            raise HTTPException(status_code=400, detail="The picture was cut before its end") from error
        except BaseException:
            await asyncio.to_thread(path.unlink, missing_ok=True)
            raise
        return path

    def append_bytes(self, path: Path, chunk: bytes) -> None:
        with path.open("ab") as file:
            file.write(chunk)

    def build_too_large_error(self) -> HTTPException:
        limit = get_settings().picture_max_size_mb
        return HTTPException(status_code=413, detail=f"A picture is {limit} MB at most")
