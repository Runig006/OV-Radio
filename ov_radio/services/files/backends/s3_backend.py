import asyncio
import os
import uuid
from contextlib import asynccontextmanager
from pathlib import Path
from typing import AsyncIterator

import aioboto3
import botocore.exceptions


NOT_FOUND_CODES = ("404", "NoSuchKey", "NotFound")


def error_code(error: botocore.exceptions.ClientError) -> str:
    # Extract error code from ClientError
    return error.response.get("Error", {}).get("Code", "Unknown")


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
    ) -> None:
        self.bucket = bucket
        self.prefix = prefix
        self.work_dir = work_dir
        self.session = session
        self.endpoint_url = endpoint_url
        self.presign_seconds = presign_seconds

    def _make_key(self, target: str) -> str:
        # Construct S3 key from prefix and target
        if self.prefix:
            return f"{self.prefix}/{target}"
        return target

    async def put(self, local: Path, target: str) -> None:
        # Upload local file to S3, consuming local
        key = self._make_key(target)

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            try:
                with open(local, "rb") as f:
                    await client.put_object(
                        Bucket=self.bucket,
                        Key=key,
                        Body=f,
                        IfNoneMatch="*",
                    )
            except botocore.exceptions.ClientError as e:
                if error_code(e) == "PreconditionFailed":
                    raise FileExistsError(f"Target already exists: {target}")
                raise

        # Delete local file after success
        await self._delete_local(local)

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
        # Download to work_dir, yield path, always delete
        key = self._make_key(target)
        file_uuid = uuid.uuid4().hex
        suffix = Path(target).suffix
        local_path = self.work_dir / f"{file_uuid}{suffix}"

        # Ensure work_dir exists
        def make_work_dir() -> None:
            self.work_dir.mkdir(parents=True, exist_ok=True)

        await asyncio.to_thread(make_work_dir)

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            response = await client.get_object(Bucket=self.bucket, Key=key)
            with open(local_path, "wb") as f:
                async for chunk in response["Body"].iter_chunks():
                    f.write(chunk)

        try:
            yield local_path
        finally:
            await self._delete_local(local_path)

    @asynccontextmanager
    async def edit_local(self, target: str) -> AsyncIterator[Path]:
        # Download to work_dir, yield path, upload on exit
        key = self._make_key(target)
        file_uuid = uuid.uuid4().hex
        suffix = Path(target).suffix
        local_path = self.work_dir / f"{file_uuid}{suffix}"

        # Ensure work_dir exists
        def make_work_dir() -> None:
            self.work_dir.mkdir(parents=True, exist_ok=True)

        await asyncio.to_thread(make_work_dir)

        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            response = await client.get_object(Bucket=self.bucket, Key=key)
            with open(local_path, "wb") as f:
                async for chunk in response["Body"].iter_chunks():
                    f.write(chunk)

        try:
            yield local_path
        except BaseException:
            # Delete temp file on any error
            await self._delete_local(local_path)
            raise

        # Upload back on normal exit only
        async with self.session.client("s3", endpoint_url=self.endpoint_url) as client:
            with open(local_path, "rb") as f:
                await client.put_object(
                    Bucket=self.bucket,
                    Key=key,
                    Body=f,
                )

        # Delete temp file
        await self._delete_local(local_path)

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
