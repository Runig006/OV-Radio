import asyncio
import hashlib
import os
import re
import shutil
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, AsyncIterator

import aioboto3
import botocore.exceptions

from ov_radio.services.files.backends.stored_file import StoredFile


NOT_FOUND_CODES = ("404", "NoSuchKey", "NotFound")

# The ETag of an object put in one piece is the md5 of its content; a multipart one ends in "-<parts>"
MD5_ETAG_PATTERN = re.compile(r"[0-9a-f]{32}")

# Folder of the cached copies inside work_dir
CACHE_FOLDER = "s3-cache"


def error_code(error: botocore.exceptions.ClientError) -> str:
    # Extract error code from ClientError
    return error.response.get("Error", {}).get("Code", "Unknown")


def read_etag(response: dict) -> str:
    # The ETag of an answer of S3, without its quotes
    return response["ETag"].strip('"')


def read_listed_md5(listed_object: dict) -> str | None:
    # The md5 an object of a listing has in its ETag, None when the ETag is not one
    etag = read_etag(listed_object)
    return etag if MD5_ETAG_PATTERN.fullmatch(etag) is not None else None


def find_shared_start(first: str, last: str) -> str:
    # The longest start both strings have in common
    length = 0
    while length < min(len(first), len(last)) and first[length] == last[length]:
        length = length + 1
    return first[:length]


class S3Backend:
    # S3 catalog backend

    def __init__(
        self,
        bucket: str,
        prefix: str,
        work_dir: Path,
        session: aioboto3.Session,
        endpoint_url: str | None,
        cache_max_bytes: int,
    ) -> None:
        self.bucket = bucket
        self.prefix = prefix
        self.work_dir = work_dir
        self.session = session
        self.endpoint_url = endpoint_url

        # Local copies of the objects, named by key and ETag: a changed object has a new ETag, so a stale copy is never
        # used. The ones used longest ago go when the folder passes the limit
        self.cache_dir = work_dir / CACHE_FOLDER
        self.cache_max_bytes = cache_max_bytes

    def make_object_key(self, target: str) -> str:
        # Construct S3 key from prefix and target
        if self.prefix:
            return f"{self.prefix}/{target}"
        return target

    async def put(self, local: Path, target: str) -> None:
        # Upload local file to S3, consuming local: it becomes the cached copy of the object
        key = self.make_object_key(target)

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

    async def delete_local_file(self, path: Path) -> None:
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

        source_key = self.make_object_key(source)
        target_key = self.make_object_key(target)
        copy_source = {
            "Bucket": self.bucket,
            "Key": source_key,
        }

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            # Copy object
            await client.copy_object(
                Bucket=self.bucket,
                CopySource=copy_source,
                Key=target_key,
            )

            # Delete original
            await client.delete_object(Bucket=self.bucket, Key=source_key)

    async def remove(self, target: str) -> None:
        # Remove target, missing is fine
        key = self.make_object_key(target)

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            await client.delete_object(Bucket=self.bucket, Key=key)

    async def trash(self, target: str) -> None:
        # Move to .trash/<target>, a missing target is a no-op
        target_exists = await self.exists(target)
        if not target_exists:
            return

        key = self.make_object_key(target)
        trash_key = self.make_object_key(f".trash/{target}")
        copy_source = {
            "Bucket": self.bucket,
            "Key": key,
        }

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            # Copy to trash
            await client.copy_object(
                Bucket=self.bucket,
                CopySource=copy_source,
                Key=trash_key,
            )

            # Delete original
            await client.delete_object(Bucket=self.bucket, Key=key)

    async def empty_trash(self, older_than: timedelta) -> int:
        # The trashed objects older than the limit go for good, a page of the listing at a time; the copy that trashed
        # an object gave it a time of its own
        limit = datetime.now(UTC) - older_than
        removed = 0
        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            paginator = client.get_paginator("list_objects_v2")
            pages = paginator.paginate(Bucket=self.bucket, Prefix=self.make_object_key(".trash/"))
            async for page in pages:
                expired = []
                for listed_object in page.get("Contents", []):
                    if listed_object["LastModified"] < limit:
                        expired_object = {
                            "Key": listed_object["Key"],
                        }
                        expired.append(expired_object)
                if expired:
                    deleted = {
                        "Objects": expired,
                    }
                    await client.delete_objects(Bucket=self.bucket, Delete=deleted)
                    removed = removed + len(expired)
        return removed

    async def exists(self, target: str) -> bool:
        # Check if target exists
        key = self.make_object_key(target)

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            try:
                await client.head_object(Bucket=self.bucket, Key=key)
                return True
            except botocore.exceptions.ClientError as e:
                if error_code(e) in NOT_FOUND_CODES:
                    return False
                raise

    async def iter_files(self, prefix: str) -> AsyncIterator[str]:
        # Keys under prefix, skipping .trash and .tmp
        async for stored_file in self.iter_stored_files(prefix):
            yield stored_file.key

    async def iter_stored_files(self, prefix: str) -> AsyncIterator[StoredFile]:
        # Files under prefix with their size, their time and the md5 of their ETag, skipping .trash and .tmp
        prefix_key = self.make_object_key(prefix) if prefix else self.prefix

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            paginator = client.get_paginator("list_objects_v2")
            pages = paginator.paginate(Bucket=self.bucket, Prefix=prefix_key)

            async for page in pages:
                contents = page.get("Contents", [])
                for obj in contents:
                    stored_file = self.make_stored_file(obj)

                    # Skip .trash and .tmp
                    parts = stored_file.key.split("/")
                    if ".trash" in parts or ".tmp" in parts:
                        continue

                    yield stored_file

    async def find_stored_files(self, keys: list[str]) -> dict[str, StoredFile]:
        # The ones of a batch of keys that are there, by key, out of a single listing from the first key to the last: a
        # batch of keys close to each other costs a request per thousand objects between them, not one per key
        if not keys:
            return {}
        keys_by_object_key = {}
        for key in keys:
            keys_by_object_key[self.make_object_key(key)] = key

        # S3 lists in UTF-8 byte order, which is the order of Python strings. StartAfter leaves its own key out, so the
        # listing starts after the first key without its last character, which goes right before it
        first_key = min(keys_by_object_key)
        last_key = max(keys_by_object_key)
        list_options = {
            "Bucket": self.bucket,
            "Prefix": find_shared_start(first_key, last_key),
        }
        if len(first_key) > 1:
            list_options["StartAfter"] = first_key[:-1]

        files_by_key: dict[str, StoredFile] = {}
        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            paginator = client.get_paginator("list_objects_v2")
            async for page in paginator.paginate(**list_options):
                for obj in page.get("Contents", []):
                    if obj["Key"] > last_key:
                        return files_by_key
                    if obj["Key"] in keys_by_object_key:
                        stored_file = self.make_stored_file(obj)
                        files_by_key[stored_file.key] = stored_file
        return files_by_key

    def make_stored_file(self, obj: dict[str, Any]) -> StoredFile:
        # A listed object, with its key without the prefix
        key = obj["Key"]
        if self.prefix and key.startswith(self.prefix + "/"):
            key = key[len(self.prefix) + 1:]
        return StoredFile(
            key=key,
            size=obj["Size"],
            modified_at=obj["LastModified"],
            md5=read_listed_md5(obj),
        )

    async def read_range(self, target: str, start: int, end: int | None) -> AsyncIterator[bytes]:
        # Read range from file
        key = self.make_object_key(target)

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

    @asynccontextmanager
    async def open_local(self, target: str) -> AsyncIterator[Path]:
        # Read-only: the cached copy of the object, downloaded first when the cache has none of its ETag
        key = self.make_object_key(target)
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
        key = self.make_object_key(target)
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
            await self.delete_local_file(local_path)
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
