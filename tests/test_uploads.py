import ov_radio.testing.test_environment  # noqa: F401

import base64
import unittest
from collections.abc import AsyncIterator

from ov_radio.config import get_settings
from ov_radio.database.sessions import engine
from ov_radio.models.user import Permission
from ov_radio.services.uploads.upload_store import get_upload_store
from ov_radio.testing.http_test_case import HttpTestCase

TUS_HEADERS = {
    "Tus-Resumable": "1.0.0",
}
FILE_NAME = "Canción.zip"
CONTENT = b"0123456789" * 10


def encode_name(name: str) -> str:
    return "filename " + base64.b64encode(name.encode("utf-8")).decode("ascii")


class TestUploads(HttpTestCase):
    # The TUS protocol of /uploads: create, append in chunks, go on from the offset, terminate

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.log_in_with("uploader", [Permission.LIBRARY_ADD])

    async def create_upload(self, size: int, name: str = FILE_NAME) -> str:
        headers = dict(TUS_HEADERS)
        headers["Upload-Length"] = str(size)
        headers["Upload-Metadata"] = encode_name(name)
        response = await self.client.post("/uploads", headers=headers)
        self.assertEqual(response.status_code, 201, msg=response.text)
        return response.headers["Location"].split("/")[-1]

    async def append(self, upload_id: str, offset: int, chunk: bytes | AsyncIterator[bytes]) -> object:
        headers = dict(TUS_HEADERS)
        headers["Upload-Offset"] = str(offset)
        headers["Content-Type"] = "application/offset+octet-stream"
        return await self.client.patch(f"/uploads/{upload_id}", headers=headers, content=chunk)

    async def test_the_capabilities_say_the_version_and_the_limit(self) -> None:
        response = await self.client.options("/uploads")
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.headers["Tus-Version"], "1.0.0")
        self.assertEqual(response.headers["Tus-Extension"], "creation,termination")
        self.assertEqual(int(response.headers["Tus-Max-Size"]), get_settings().staging_max_size_mb * 1024 * 1024)

    async def test_an_upload_in_chunks_goes_on_from_its_offset(self) -> None:
        upload_id = await self.create_upload(len(CONTENT))
        head = await self.client.head(f"/uploads/{upload_id}", headers=TUS_HEADERS)
        self.assertEqual(head.headers["Upload-Offset"], "0")
        self.assertEqual(head.headers["Upload-Length"], str(len(CONTENT)))

        first = await self.append(upload_id, 0, CONTENT[:40])
        self.assertEqual(first.status_code, 204)
        self.assertEqual(first.headers["Upload-Offset"], "40")
        head = await self.client.head(f"/uploads/{upload_id}", headers=TUS_HEADERS)
        self.assertEqual(head.headers["Upload-Offset"], "40")
        second = await self.append(upload_id, 40, CONTENT[40:])
        self.assertEqual(second.headers["Upload-Offset"], str(len(CONTENT)))

        upload = get_upload_store().find_finished_upload(upload_id)
        self.assertEqual(upload, {"file_name": FILE_NAME, "size": len(CONTENT)})
        self.assertEqual(get_upload_store().get_path(upload_id).read_bytes(), CONTENT)

    async def test_no_connection_is_held_while_the_bytes_arrive(self) -> None:
        upload_id = await self.create_upload(len(CONTENT))
        held_counts = []

        async def send_slowly() -> AsyncIterator[bytes]:
            for start in (0, 50):
                held_counts.append(engine.pool.checkedout())
                yield CONTENT[start:start + 50]

        response = await self.append(upload_id, 0, send_slowly())
        self.assertEqual(response.status_code, 204)
        self.assertEqual(response.headers["Upload-Offset"], str(len(CONTENT)))
        self.assertEqual(held_counts, [0, 0])

    async def test_a_chunk_at_another_offset_is_409_and_writes_nothing(self) -> None:
        upload_id = await self.create_upload(len(CONTENT))
        await self.append(upload_id, 0, CONTENT[:10])
        response = await self.append(upload_id, 0, CONTENT[:10])
        self.assertEqual(response.status_code, 409)
        self.assertEqual(get_upload_store().get_offset(upload_id), 10)

    async def test_wrong_requests_are_refused(self) -> None:
        headers = dict(TUS_HEADERS)
        headers["Upload-Length"] = "10"
        self.assertEqual((await self.client.post("/uploads", headers=headers)).status_code, 400)
        headers["Upload-Metadata"] = encode_name("a.zip")
        headers["Upload-Length"] = "0"
        self.assertEqual((await self.client.post("/uploads", headers=headers)).status_code, 400)
        headers["Upload-Length"] = str(get_settings().staging_max_size_mb * 1024 * 1024 + 1)
        self.assertEqual((await self.client.post("/uploads", headers=headers)).status_code, 413)

        upload_id = await self.create_upload(len(CONTENT))
        wrong_type = await self.client.patch(f"/uploads/{upload_id}", headers=TUS_HEADERS, content=b"x")
        self.assertEqual(wrong_type.status_code, 415)
        self.assertEqual((await self.client.head("/uploads/../../etc", headers=TUS_HEADERS)).status_code, 404)

    async def test_a_terminated_upload_is_gone(self) -> None:
        upload_id = await self.create_upload(len(CONTENT))
        await self.append(upload_id, 0, CONTENT[:10])
        response = await self.client.delete(f"/uploads/{upload_id}", headers=TUS_HEADERS)
        self.assertEqual(response.status_code, 204)
        self.assertEqual((await self.client.head(f"/uploads/{upload_id}", headers=TUS_HEADERS)).status_code, 404)
        self.assertFalse(get_upload_store().get_path(upload_id).exists())


if __name__ == "__main__":
    unittest.main()
