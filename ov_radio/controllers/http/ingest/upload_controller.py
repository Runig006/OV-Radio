import asyncio
import base64
import binascii

from fastapi import APIRouter, Depends, Request, Response
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.requests import ClientDisconnect

from ov_radio.config import get_settings
from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.base.http_controller import HttpController
from ov_radio.database.sessions import get_session
from ov_radio.models.user import Permission
from ov_radio.services.uploads.upload_conflict_error import UploadConflictError
from ov_radio.services.uploads.upload_store import get_upload_store

TUS_VERSION = "1.0.0"
OFFSET_CONTENT_TYPE = "application/offset+octet-stream"


# The TUS 1.0.0 protocol (tus.io), core, creation and termination: an upload that is cut goes on from the offset HEAD gives
class UploadController(HttpController):
    PREFIX: str = "uploads"

    async def read_capabilities(self) -> Response:
        headers = {
            "Tus-Version": TUS_VERSION,
            "Tus-Extension": "creation,termination",
            "Tus-Max-Size": str(self.build_max_size()),
        }
        return self.build_response(204, headers)

    async def start_upload(self, request: Request) -> Response:
        size = self.parse_number(request.headers.get("Upload-Length"))
        if size is None or size < 1:
            return self.build_error(400, "Upload-Length must be a number of bytes, 1 or more")
        file_name = self.read_file_name(request.headers.get("Upload-Metadata"))
        if file_name is None:
            return self.build_error(400, "Upload-Metadata must have the filename in base64")
        if size > self.build_max_size():
            return self.build_error(413, "The file is bigger than the staging limit")

        upload_id = await get_upload_store().create_upload(file_name, size)

        # Relative to the address of the request: behind the proxy the API lives under a prefix it does not know
        headers = {"Location": f"{self.PREFIX}/{upload_id}"}
        return self.build_response(201, headers)

    async def read_upload_offset(self, upload_id: str) -> Response:
        store = get_upload_store()
        upload = await asyncio.to_thread(store.read_upload, upload_id)
        offset = await asyncio.to_thread(store.get_offset, upload_id)
        headers = {
            "Upload-Offset": str(offset),
            "Upload-Length": str(upload["size"]),
            "Cache-Control": "no-store",
        }
        return self.build_response(200, headers)

    async def append_chunk(self, upload_id: str, request: Request,
                           session: AsyncSession = Depends(get_session)) -> Response:
        if request.headers.get("Content-Type") != OFFSET_CONTENT_TYPE:
            return self.build_error(415, f"Content-Type must be {OFFSET_CONTENT_TYPE}")
        offset = self.parse_number(request.headers.get("Upload-Offset"))
        if offset is None:
            return self.build_error(400, "Upload-Offset must be a number")

        # The session that read the user is not needed while the bytes arrive
        await session.commit()
        try:
            new_offset = await get_upload_store().append_stream(upload_id, offset, request.stream())
        except UploadConflictError as error:
            return self.build_error(409, str(error))
        except ClientDisconnect:
            # The bytes received are kept; the answer is for nobody
            return Response(status_code=400)

        headers = {"Upload-Offset": str(new_offset)}
        return self.build_response(204, headers)

    async def terminate_upload(self, upload_id: str) -> Response:
        store = get_upload_store()
        await asyncio.to_thread(store.read_upload, upload_id)
        await asyncio.to_thread(store.delete_upload, upload_id)
        return self.build_response(204, {})

    def build_router(self) -> APIRouter:
        router = APIRouter(
            prefix=f"/{self.PREFIX}",
            tags=[self.PREFIX],
            dependencies=[Depends(require_permission(Permission.LIBRARY_ADD))],
        )
        router.add_api_route("", self.read_capabilities, methods=["OPTIONS"], name="options")
        router.add_api_route("", self.start_upload, methods=["POST"], name="create")
        router.add_api_route("/{upload_id}", self.read_upload_offset, methods=["HEAD"], name="offset")
        router.add_api_route("/{upload_id}", self.append_chunk, methods=["PATCH"], name="append")
        router.add_api_route("/{upload_id}", self.terminate_upload, methods=["DELETE"], name="terminate")
        return router

    def build_max_size(self) -> int:
        return get_settings().staging_max_size_mb * 1024 * 1024

    def build_response(self, status_code: int, headers: dict[str, str]) -> Response:
        # Every answer says which version of the protocol it speaks
        headers["Tus-Resumable"] = TUS_VERSION
        return Response(status_code=status_code, headers=headers)

    def build_error(self, status_code: int, message: str) -> Response:
        headers = {
            "Tus-Resumable": TUS_VERSION,
        }
        return Response(content=message, status_code=status_code, media_type="text/plain", headers=headers)

    def parse_number(self, text: str | None) -> int | None:
        if text is None:
            return None
        try:
            return int(text)
        except ValueError:
            return None

    def read_file_name(self, metadata: str | None) -> str | None:
        # Upload-Metadata is "key base64value" pairs separated by commas; the name of the file has the key filename
        if metadata is None:
            return None
        for pair in metadata.split(","):
            parts = pair.strip().split(" ")
            if len(parts) == 2 and parts[0] == "filename":
                return self.decode_text(parts[1])
        return None

    def decode_text(self, encoded: str) -> str | None:
        try:
            return base64.b64decode(encoded, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError):
            return None
