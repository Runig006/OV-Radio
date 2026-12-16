import asyncio
import hashlib
import logging
import re
import shutil
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.genre_service import GenreService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backend_builder import get_file_service
from ov_radio.services.uploads.upload_store import get_upload_store

from .file_tags import FileTags

logger = logging.getLogger(__name__)

# Provider of the external ids of the files: the md5 of the file
PROVIDER = "local"

# Size of the blocks read to hash a file
HASH_BLOCK_SIZE = 1024 * 1024

# The suffix of the copy given to stage, when it is a plain extension
SUFFIX_PATTERN = re.compile(r"\.[a-z0-9]{1,8}")


class LocalSongs:
    # The songs of uploaded files, in their order. The external id of a song is the md5 of its file: the same file
    # uploaded twice is the same song, and a retry of the work finds the ones it did

    def __init__(self, session: AsyncSession, cache_dir: Path, module_name: str) -> None:
        self.session = session
        self.song_service = SongService(session)
        self.artist_service = ArtistService(session)
        self.album_service = AlbumService(session)
        self.genre_service = GenreService(session)
        self.cache_dir = cache_dir
        self.module_name = module_name

    async def iterate_songs(self, upload_ids: list[str]) -> AsyncIterator[Song]:
        done_upload_ids = []
        for upload_id in upload_ids:
            song, is_done = await self.process_upload(upload_id)
            if is_done:
                done_upload_ids.append(upload_id)
            yield song

        # The uploads of the songs that are done go away; the failed ones keep theirs for a retry
        store = get_upload_store()
        for upload_id in done_upload_ids:
            await asyncio.to_thread(store.delete_upload, upload_id)

    async def process_upload(self, upload_id: str) -> tuple[Song, bool]:
        # The song of the upload, and whether the upload is done with
        store = get_upload_store()
        upload = await asyncio.to_thread(store.read_upload, upload_id)
        path = store.get_path(upload_id)
        md5 = await asyncio.to_thread(self.compute_md5, path)

        song = await self.find_song(md5)
        is_reserved = False
        if song is None:
            song = await self.reserve_song(path, upload["file_name"], md5)
            is_reserved = song.file_status == FileStatus.DOWNLOADING
        elif song.deleted_at is not None:
            # The user brings back a song that was deleted
            item = {
                "id": song.id,
                "deleted_at": None,
                "file_status": FileStatus.FAILED,
            }
            song = await self.save_song(item)

        if not is_reserved and song.file_status not in (FileStatus.FAILED, FileStatus.MISSING):
            return song, True
        return await self.download_song(song, upload_id, path, upload["file_name"])

    async def download_song(self, song: Song, upload_id: str, path: Path, file_name: str) -> tuple[Song, bool]:
        if song.file_status != FileStatus.DOWNLOADING:
            item = {
                "id": song.id,
                "file_status": FileStatus.DOWNLOADING,
            }
            song = await self.save_song(item)

        # Stage consumes its file, so it gets a copy: a retry needs the upload
        copy_path = self.cache_dir / f"{upload_id}{self.build_suffix(file_name)}"
        logger.info(f"Staging upload {upload_id} for song {song.id}")
        try:
            await asyncio.to_thread(shutil.copyfile, path, copy_path)
            file_ref = await get_file_service().stage(copy_path)
        except Exception:
            logger.exception(f"Upload {upload_id} failed")
            item = {
                "id": song.id,
                "file_status": FileStatus.FAILED,
            }
            failed_song = await self.save_song(item)
            return failed_song, False

        item = {
            "id": song.id,
            "file": file_ref,
            "file_status": FileStatus.PENDING,
        }
        staged_song = await self.save_song(item)
        return staged_song, True

    async def find_song(self, md5: str) -> Song | None:
        songs = await self.song_service.find_songs_by_external_ids(PROVIDER, [md5])
        if not songs:
            return None
        return songs[0]

    async def reserve_song(self, path: Path, file_name: str, md5: str) -> Song:
        tags = await asyncio.to_thread(FileTags, path, file_name)
        relations = await self.build_relations(tags)
        external_id = {
            "provider": PROVIDER,
            "external_id": md5,
            "source": self.module_name,
            "extras": {},
        }
        item = {
            "title": tags.build_title(),
            "duration": tags.build_duration(),
            "origin": SongOrigin.UPLOAD,
            "file_status": FileStatus.DOWNLOADING,
            "info_status": InfoStatus.PENDING,
            "info_hint": tags.build_info_hint(),
            "external_ids": [external_id],
        }
        item.update(relations)
        return await self.save_song(item)

    async def build_relations(self, tags: FileTags) -> dict[str, Any]:
        relations: dict[str, Any] = {}
        artist_ids = await self.save_named_ids(self.artist_service, tags.get_artists())
        if artist_ids:
            relations["artists"] = self.build_artist_entries(artist_ids)

        album_name = tags.get_album()
        if album_name is not None:
            album_artist_id = await self.find_album_artist_id(tags, artist_ids)
            if album_artist_id is not None:
                relations["albums"] = await self.save_album_entries(tags, album_name, album_artist_id)

        genre_ids = await self.save_named_ids(self.genre_service, tags.get_genres())
        if genre_ids:
            relations["genre_ids"] = genre_ids
        return relations

    def build_artist_entries(self, artist_ids: list[int]) -> list[dict[str, Any]]:
        # The first artist is the primary one
        entries = []
        for artist_id in artist_ids:
            entry = {
                "artist_id": artist_id,
                "is_primary": len(entries) == 0,
            }
            entries.append(entry)
        return entries

    async def find_album_artist_id(self, tags: FileTags, artist_ids: list[int]) -> int | None:
        # The album artist of the tags, else the first artist of the song
        album_artist_name = tags.get_album_artist()
        if album_artist_name is not None:
            album_artist_ids = await self.save_named_ids(self.artist_service, [album_artist_name])
            return album_artist_ids[0]
        if artist_ids:
            return artist_ids[0]
        return None

    async def save_album_entries(self, tags: FileTags, album_name: str, album_artist_id: int) -> list[dict[str, Any]]:
        album_item = {
            "name": album_name,
            "artist_id": album_artist_id,
            "year": tags.get_year(),
        }
        albums = await self.album_service.save([album_item])
        album_entry = {
            "album_id": albums[0].id,
            "disc": tags.get_disc(),
            "track": tags.get_track(),
            "is_primary": True,
        }
        return [album_entry]

    async def save_named_ids(self, service: BasicCrudService, names: list[str]) -> list[int]:
        # One row per name; the ids in the order of the names, without repeats
        if not names:
            return []
        items = []
        for name in names:
            item = {"name": name}
            items.append(item)
        models = await service.save(items)
        ids = []
        for model in models:
            if model.id not in ids:
                ids.append(model.id)
        return ids

    async def save_song(self, item: dict[str, Any]) -> Song:
        songs = await self.song_service.save([item])
        return songs[0]

    def build_suffix(self, file_name: str) -> str:
        suffix = Path(file_name).suffix.lower()
        if SUFFIX_PATTERN.fullmatch(suffix) is None:
            return ""
        return suffix

    def compute_md5(self, path: Path) -> str:
        digest = hashlib.md5()
        with path.open("rb") as file:
            block = file.read(HASH_BLOCK_SIZE)
            while block:
                digest.update(block)
                block = file.read(HASH_BLOCK_SIZE)
        return digest.hexdigest()
