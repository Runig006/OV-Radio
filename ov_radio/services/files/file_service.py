import asyncio
import hashlib
import logging
import shutil
import uuid
from pathlib import Path

import av

from ov_radio.casts.catalog_path import validate_key
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.song import Song
from ov_radio.services.files.audio_cutter import AudioCutter
from ov_radio.services.files.backends.base_backend import BaseBackend
from ov_radio.services.files.converters.ogg_converter import OggConverter
from ov_radio.services.files.opus_tags import OpusTags
from ov_radio.services.files.converters.webp_converter import WebpConverter

logger = logging.getLogger(__name__)


class FileService:
    # Refs are "<backend name>://<key>"; every backend is treated the same

    def __init__(self, backends: dict[str, BaseBackend], work_dir: Path) -> None:
        self.backends = backends
        self.work_dir = work_dir
        self.ogg_converter = OggConverter()
        self.webp_converter = WebpConverter()
        self.tags = OpusTags()
        self.audio_cutter = AudioCutter()

    def backend(self, name: str) -> BaseBackend:
        # Backend by name
        if name not in self.backends:
            raise ValueError(f"Unknown backend: {name}")
        return self.backends[name]

    def split_ref(self, ref: str) -> tuple[str, str]:
        # Backend name and validated key of a ref
        if "://" not in ref:
            raise ValueError(f"Invalid ref, missing ://: {ref}")

        name, raw_key = ref.split("://", 1)
        self.backend(name)
        return name, validate_key(raw_key)

    def make_ref(self, name: str, key: str) -> str:
        # Ref from a backend name and a key, both validated
        self.backend(name)
        return f"{name}://{validate_key(key)}"

    def has_audio(self, local: Path) -> bool:
        # Audio stream inside the file, read by FFmpeg
        with av.open(str(local)) as source:
            return len(source.streams.audio) > 0

    async def measure_duration(self, ref: str) -> float:
        # Seconds of audio of the file of the ref, to the millisecond, measured by FFmpeg: the file says how long it is, not
        # the downloader
        name, key = self.split_ref(ref)
        async with self.backend(name).open_local(key) as local:
            return await asyncio.to_thread(self.read_duration, local)

    def read_duration(self, local: Path) -> float:
        with av.open(str(local)) as source:
            if source.duration is None:
                raise ValueError(f"FFmpeg gives no duration for {local.name}")
            return round(source.duration / av.time_base, 3)

    async def convert(self, local: Path) -> Path:
        # Audio to Ogg Opus, anything else to WebP; the local file is replaced by the result
        if await asyncio.to_thread(self.has_audio, local):
            return await self.ogg_converter.normalize(local)
        return await self.webp_converter.normalize(local)

    async def stage(self, local: Path) -> str:
        # Converted, then put in staging under a new key (consumes local)
        converted = await self.convert(local)
        return await self.backend("temp").stage(converted)

    async def stage_picture(self, local: Path) -> str:
        # Converted to WebP whatever it has, then put in staging under a new key (consumes local); a file FFmpeg cannot
        # read a picture from is refused
        try:
            converted = await self.webp_converter.normalize(local)
        except av.FFmpegError as error:
            raise InvalidInputError(f"The file is not a picture: {error}") from error
        return await self.backend("temp").stage(converted)

    async def write_tags(self, ref: str, song: Song) -> None:
        # The comments of the song, and its cover when it has one, into the file of the ref, wherever it is; the song
        # needs the relations of OpusTags.build_comments loaded
        cover = await self.read_cover(song)
        comments = self.tags.build_comments(song, cover)
        name, key = self.split_ref(ref)
        async with self.backend(name).edit_local(key) as local:
            await asyncio.to_thread(self.tags.write, local, comments)

    async def read_cover(self, song: Song) -> bytes | None:
        # The cover shown for the song, read from wherever it is; a cover whose file is gone leaves the song without one
        ref = song.get_cover_ref()
        if ref is None:
            return None
        if not await self.exists(ref):
            logger.warning("The cover %s of song %s is gone, its file goes without cover", ref, song.id)
            return None
        return await self.read_bytes(ref)

    async def cut(self, ref: str, start_ms: int, end_ms: int) -> None:
        # Only the audio between the two points stays in the file of the ref, wherever it is; the old file is gone
        name, key = self.split_ref(ref)
        async with self.backend(name).edit_local(key) as local:
            await self.audio_cutter.cut(local, start_ms, end_ms)

    async def exists(self, ref: str) -> bool:
        # Check if the ref exists
        name, key = self.split_ref(ref)
        return await self.backend(name).exists(key)

    async def remove(self, ref: str) -> None:
        # Remove the ref, missing is fine
        name, key = self.split_ref(ref)
        await self.backend(name).remove(key)

    async def trash(self, ref: str) -> None:
        # Move the ref to the trash of its backend
        name, key = self.split_ref(ref)
        await self.backend(name).trash(key)

    async def transfer(self, source_ref: str, target_ref: str) -> None:
        # Move a file inside a backend, or copy it across backends and remove the source
        source_name, source_key = self.split_ref(source_ref)
        target_name, target_key = self.split_ref(target_ref)
        source = self.backend(source_name)
        target = self.backend(target_name)

        # Same backend
        if source_name == target_name:
            await source.move(source_key, target_key)
            return

        # Different backends, the target must be free
        if await target.exists(target_key):
            raise FileExistsError(f"Target already exists: {target_ref}")

        # Work copy, consumed by put
        await asyncio.to_thread(self.work_dir.mkdir, parents=True, exist_ok=True)
        copy = self.work_dir / f"{uuid.uuid4().hex}{Path(source_key).suffix}"
        try:
            async with source.open_local(source_key) as path:
                await asyncio.to_thread(shutil.copy2, path, copy)
            await target.put(copy, target_key)
        except BaseException:
            await asyncio.to_thread(copy.unlink, missing_ok=True)
            raise

        # Source goes away only after the target has it
        await source.remove(source_key)

    async def checksum(self, ref: str) -> tuple[str, int]:
        # MD5 hex and size, streamed
        name, key = self.split_ref(ref)
        digest = hashlib.md5()
        size = 0
        async for chunk in self.backend(name).read_range(key, 0, None):
            digest.update(chunk)
            size += len(chunk)
        return digest.hexdigest(), size

    async def compute_sha1(self, ref: str) -> str:
        # SHA-1 hex, streamed
        name, key = self.split_ref(ref)
        digest = hashlib.sha1()
        async for chunk in self.backend(name).read_range(key, 0, None):
            digest.update(chunk)
        return digest.hexdigest()

    async def read_bytes(self, ref: str) -> bytes:
        # The whole file, for small ones like pictures
        name, key = self.split_ref(ref)
        chunks: list[bytes] = []
        async for chunk in self.backend(name).read_range(key, 0, None):
            chunks.append(chunk)
        return b"".join(chunks)
