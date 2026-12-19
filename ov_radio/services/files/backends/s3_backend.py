import asyncio
import hashlib
import os
import shutil
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any, AsyncIterator

import aioboto3
import botocore.exceptions


NOT_FOUND_CODES = ("404", "NoSuchKey", "NotFound")

# Folder of the cached copies inside work_dir
CACHE_FOLDER = "s3-cache"


def error_code(error: botocore.exceptions.ClientError) -> str:
    # Extract error code from ClientError
    return error.response.get("Error", {}).get("Code", "Unknown")


def read_etag(response: dict) -> str:
    # The ETag of an answer of S3, without its quotes
    return response["ETag"].strip('"')


class S3Backend:
    # S3 catalog backend

    def __init__(
        self,
        bucket: str,
        prefix: str,
        work_dir: Path,
        session: aioboto3.Session,
        endpoint_url: str | None,
        presign_seconds: int,
        cache_max_bytes: int,
    ) -> None:
        self.bucket = bucket
        self.prefix = prefix
        self.work_dir = work_dir
        self.session = session
        self.endpoint_url = endpoint_url
        self.presign_seconds = presign_seconds

        # Local copies of the objects, named by key and ETag: a changed object has a new ETag, so a stale copy is never
        # used. The ones used longest ago go when the folder passes the limit
        self.cache_dir = work_dir / CACHE_FOLDER
        self.cache_max_bytes = cache_max_bytes

    def _make_key(self, target: str) -> str:
        # Construct S3 key from prefix and target
        if self.prefix:
            return f"{self.prefix}/{target}"
        return target

    async def put(self, local: Path, target: str) -> None:
        # Upload local file to S3, consuming local: it becomes the cached copy of the object
        key = self._make_key(target)

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            try:
                with open(local, "rb") as f:
                    response = await client.put_object(
                        Bucket=self.bucket,
                        Key=key,
                        Body=f,
                        IfNoneMatch="*",
                    )
            except botocore.exceptions.ClientError as e:
                if error_code(e) == "PreconditionFailed":
                    raise FileExistsError(f"Target already exists: {target}")
                raise

        await self.keep_in_cache(local, key, read_etag(response))

    async def _delete_local(self, path: Path) -> None:
        # Delete a local file if it is still there
        def delete_file() -> None:
            if path.exists():
                path.unlink()

        await asyncio.to_thread(delete_file)

    async def move(self, source: str, target: str) -> None:
        # Move from source to target
        source_exists = await self.exists(source)
        if not source_exists:
            raise FileNotFoundError(f"Source not found: {source}")

        target_exists = await self.exists(target)
        if target_exists:
            raise FileExistsError(f"Target already exists: {target}")

        source_key = self._make_key(source)
        target_key = self._make_key(target)

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            # Copy object
            await client.copy_object(
                Bucket=self.bucket,
                CopySource={"Bucket": self.bucket, "Key": source_key},
                Key=target_key,
            )

            # Delete original
            await client.delete_object(Bucket=self.bucket, Key=source_key)

    async def remove(self, target: str) -> None:
        # Remove target, missing is fine
        key = self._make_key(target)

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            await client.delete_object(Bucket=self.bucket, Key=key)

    async def trash(self, target: str) -> None:
        # Move to .trash/<target>, a missing target is a no-op
        target_exists = await self.exists(target)
        if not target_exists:
            return

        key = self._make_key(target)
        trash_key = self._make_key(f".trash/{target}")

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            # Copy to trash
            await client.copy_object(
                Bucket=self.bucket,
                CopySource={"Bucket": self.bucket, "Key": key},
                Key=trash_key,
            )

            # Delete original
            await client.delete_object(Bucket=self.bucket, Key=key)

    async def exists(self, target: str) -> bool:
        # Check if target exists
        key = self._make_key(target)

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            try:
                await client.head_object(Bucket=self.bucket, Key=key)
                return True
            except botocore.exceptions.ClientError as e:
                if error_code(e) in NOT_FOUND_CODES:
                    return False
                raise

    async def iter_files(self, prefix: str) -> AsyncIterator[str]:
        # Iterate over files under prefix
        prefix_key = self._make_key(prefix) if prefix else self.prefix

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            paginator = client.get_paginator("list_objects_v2")
            pages = paginator.paginate(Bucket=self.bucket, Prefix=prefix_key)

            async for page in pages:
                contents = page.get("Contents", [])
                for obj in contents:
                    key = obj["Key"]

                    # Strip prefix
                    if self.prefix and key.startswith(self.prefix + "/"):
                        key = key[len(self.prefix) + 1:]

                    # Skip .trash and .tmp
                    parts = key.split("/")
                    if ".trash" in parts or ".tmp" in parts:
                        continue

                    yield key

    async def read_range(self, target: str, start: int, end: int | None) -> AsyncIterator[bytes]:
        # Read range from file
        key = self._make_key(target)

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            if end is None:
                range_str = f"bytes={start}-"
            else:
                range_str = f"bytes={start}-{end}"

            response = await client.get_object(Bucket=self.bucket, Key=key, Range=range_str)
            body = response["Body"]

            while True:
                chunk = await body.read(65536)
                if not chunk:
                    break
                yield chunk

    async def download_url(self, target: str) -> str | None:
        # Return presigned URL for S3
        key = self._make_key(target)

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            url = await client.generate_presigned_url(
                "get_object",
                Params={"Bucket": self.bucket, "Key": key},
                ExpiresIn=self.presign_seconds,
            )
        return url

    @asynccontextmanager
    async def open_local(self, target: str) -> AsyncIterator[Path]:
        # Read-only: the cached copy of the object, downloaded first when the cache has none of its ETag
        key = self._make_key(target)
        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            cache_path = self.build_cache_path(key, await self.read_object_etag(client, key, target))
            if await asyncio.to_thread(cache_path.exists):
                await asyncio.to_thread(os.utime, cache_path)
            else:
                download_path, etag = await self.download_object(client, key, target)
                cache_path = await self.keep_in_cache(download_path, key, etag)
        yield cache_path

    @asynccontextmanager
    async def edit_local(self, target: str) -> AsyncIterator[Path]:
        # A work copy, taken from the cache when it has the object; on normal exit it is uploaded and becomes the cached
        # copy, on any error it is deleted
        key = self._make_key(target)
        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            cache_path = self.build_cache_path(key, await self.read_object_etag(client, key, target))
            if await asyncio.to_thread(cache_path.exists):
                local_path = await self.new_work_path(target)
                await asyncio.to_thread(shutil.copyfile, cache_path, local_path)
            else:
                local_path, _ = await self.download_object(client, key, target)

        try:
            yield local_path
        except BaseException:
            await self._delete_local(local_path)
            raise

        # Upload back on normal exit only
        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            with open(local_path, "rb") as f:
                response = await client.put_object(
                    Bucket=self.bucket,
                    Key=key,
                    Body=f,
                )
        await self.keep_in_cache(local_path, key, read_etag(response))

    # region Cache

    async def read_object_etag(self, client: Any, key: str, target: str) -> str:
        try:
            head = await client.head_object(Bucket=self.bucket, Key=key)
        except botocore.exceptions.ClientError as error:
            if error_code(error) in NOT_FOUND_CODES:
                raise FileNotFoundError(f"Not found: {target}") from error
            raise
        return read_etag(head)

    async def download_object(self, client: Any, key: str, target: str) -> tuple[Path, str]:
        # The object into a new work file, with the ETag of what was downloaded
        local_path = await self.new_work_path(target)
        try:
            response = await client.get_object(Bucket=self.bucket, Key=key)
        except botocore.exceptions.ClientError as error:
            if error_code(error) in NOT_FOUND_CODES:
                raise FileNotFoundError(f"Not found: {target}") from error
            raise
        with open(local_path, "wb") as f:
            async for chunk in response["Body"].iter_chunks():
                f.write(chunk)
        return local_path, read_etag(response)

    async def new_work_path(self, target: str) -> Path:
        await asyncio.to_thread(self.work_dir.mkdir, parents=True, exist_ok=True)
        return self.work_dir / f"{uuid.uuid4().hex}{Path(target).suffix}"

    def build_cache_path(self, key: str, etag: str) -> Path:
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()
        return self.cache_dir / f"{digest}-{etag}{Path(key).suffix}"

    async def keep_in_cache(self, local: Path, key: str, etag: str) -> Path:
        # The file becomes the cached copy of the object (consumes local); then the cache is trimmed to its limit
        cache_path = self.build_cache_path(key, etag)
        await asyncio.to_thread(self.cache_dir.mkdir, parents=True, exist_ok=True)
        await asyncio.to_thread(shutil.move, local, cache_path)
        await asyncio.to_thread(self.trim_cache, cache_path)
        return cache_path

    def trim_cache(self, kept_path: Path) -> None:
        # The copies used longest ago go first, until the folder fits the limit; the one just kept is about to be used
        paths = list(self.cache_dir.iterdir())
        paths.sort(key=self.read_used_time)
        total = 0
        for path in paths:
            total = total + path.stat().st_size
        for path in paths:
            if total <= self.cache_max_bytes:
                return
            if path == kept_path:
                continue
            total = total - path.stat().st_size
            path.unlink(missing_ok=True)

    def read_used_time(self, path: Path) -> float:
        # A hit touches its copy, so the modification time is the last use
        return path.stat().st_mtime

    # endregion

    @classmethod
    def make_session(
        cls,
        access_key: str | None,
        secret_key: str | None,
        region: str,
    ) -> aioboto3.Session:
        # Create aioboto3 session
        return aioboto3.Session(
            aws_access_key_id=access_key,
            aws_secret_access_key=secret_key,
            region_name=region,
        )
