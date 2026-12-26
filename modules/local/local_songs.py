import asyncio
import hashlib
import shutil
import uuid
from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

import av
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.modules.errors.invalid_ref_error import InvalidRefError
from ov_radio.modules.module_log import LogSeverity, log, log_exception
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.genre_service import GenreService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backend_builder import get_file_service
from ov_radio.services.uploads.upload_store import get_upload_store

from .archive_reader import ArchiveReader
from .file_tags import FileTags

# Provider and key type of the external ids of the files: the md5 of the file
PROVIDER = "local"
KEY_TYPE = "id"

# Size of the blocks read to hash a file
HASH_BLOCK_SIZE = 1024 * 1024

# The suffix of the file given to stage: the converter reads the content, not the name, and what is already Ogg Opus
# keeps its name, so it must be one staging takes
STAGE_SUFFIX = ".opus"

# Album artist names, folded, that mean various artists: an album with one of them has no artists
VARIOUS_NAMES = ("various artists", "various", "varios artistas", "varios", "va", "v a")


def has_audio(path: Path) -> bool:
    # Audio stream inside the file, read by FFmpeg: a file FFmpeg cannot read has none
    try:
        return get_file_service().has_audio(path)
    except av.FFmpegError:
        return False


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

    async def iterate_songs(self, upload_ids: list[str]) -> AsyncIterator[tuple[Song, bool]]:
        done_upload_ids = []
        for upload_id in upload_ids:
            is_upload_done = True
            async for song, is_done, is_downloaded in self.iterate_upload(upload_id):
                if not is_done:
                    is_upload_done = False
                yield song, is_downloaded
            if is_upload_done:
                done_upload_ids.append(upload_id)

        # The uploads whose songs are all done go away; the failed ones keep theirs for a retry
        store = get_upload_store()
        for upload_id in done_upload_ids:
            await asyncio.to_thread(store.delete_upload, upload_id)

    async def iterate_upload(self, upload_id: str) -> AsyncIterator[tuple[Song, bool, bool]]:
        # The songs of an upload, each with whether it is done with and whether it was downloaded just now: an archive
        # gives one per audio file inside it
        store = get_upload_store()
        upload = await asyncio.to_thread(store.read_upload, upload_id)
        path = store.get_path(upload_id)
        file_name = upload["file_name"]
        reader = ArchiveReader(path, file_name)
        is_archive = await asyncio.to_thread(reader.is_archive)
        if is_archive:
            async for song, is_done, is_downloaded in self.iterate_archive(upload_id, reader):
                yield song, is_done, is_downloaded
            return
        song, is_done, is_downloaded = await self.process_file(upload_id, path, file_name, False)
        yield song, is_done, is_downloaded

    async def iterate_archive(self, upload_id: str, reader: ArchiveReader) -> AsyncIterator[tuple[Song, bool, bool]]:
        # Extracted into the cache; each audio file becomes a song as if it had been uploaded alone
        folder = self.cache_dir / upload_id
        audio_paths = await asyncio.to_thread(reader.extract, folder)
        has_any_audio = False
        for audio_path in audio_paths:
            file_has_audio = await asyncio.to_thread(has_audio, audio_path)
            if not file_has_audio:
                log(LogSeverity.WARNING, f"File {audio_path.name} of {reader.file_name} has no audio, it is skipped")
                continue
            has_any_audio = True
            song, is_done, is_downloaded = await self.process_file(upload_id, audio_path, audio_path.name, True)
            yield song, is_done, is_downloaded
        if not has_any_audio:
            raise InvalidRefError(f"{reader.file_name} has no audio files")

    async def process_file(self, upload_id: str, path: Path, file_name: str,
                           is_consumable: bool) -> tuple[Song, bool, bool]:
        # The song of a file, whether it is done with and whether it was downloaded just now; the file is consumed only
        # when is_consumable
        md5 = await asyncio.to_thread(self.compute_md5, path)

        song = await self.find_song(md5)
        is_reserved = False
        if song is None:
            song = await self.reserve_song(path, file_name, md5)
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
            return song, True, False
        return await self.download_song(song, upload_id, path, file_name, is_consumable)

    async def download_song(self, song: Song, upload_id: str, path: Path, file_name: str,
                            is_consumable: bool) -> tuple[Song, bool, bool]:
        if song.file_status != FileStatus.DOWNLOADING:
            item = {
                "id": song.id,
                "file_status": FileStatus.DOWNLOADING,
            }
            song = await self.save_song(item)

        # Stage consumes its file: a plain upload gives it a copy, as a retry needs the upload; a file of an archive is
        # moved. Either way it has a new unique name, so two files with the same stem never overwrite each other
        stage_path = self.cache_dir / f"{uuid.uuid4().hex}{STAGE_SUFFIX}"
        log(LogSeverity.INFO, f"Staging {file_name} of upload {upload_id} for song {song.id}")
        try:
            if is_consumable:
                await asyncio.to_thread(shutil.move, path, stage_path)
            else:
                await asyncio.to_thread(shutil.copyfile, path, stage_path)
            file_ref = await get_file_service().stage(stage_path)
        except Exception:
            log_exception(f"Upload {upload_id} failed on {file_name}")
            item = {
                "id": song.id,
                "file_status": FileStatus.FAILED,
            }
            failed_song = await self.save_song(item)
            return failed_song, False, False

        # The gain was of the audio it had
        item = {
            "id": song.id,
            "file": file_ref,
            "file_status": FileStatus.PENDING,
            "replaygain_track_gain": None,
            "replaygain_track_peak": None,
        }
        staged_song = await self.save_song(item)
        return staged_song, True, True

    async def find_song(self, md5: str) -> Song | None:
        songs = await self.song_service.find_songs_by_external_ids(PROVIDER, KEY_TYPE, [md5])
        if not songs:
            return None
        return songs[0]

    async def reserve_song(self, path: Path, file_name: str, md5: str) -> Song:
        tags = await asyncio.to_thread(FileTags, path, file_name)
        relations = await self.build_relations(tags)
        external_id = {
            "provider": PROVIDER,
            "key_type": KEY_TYPE,
            "external_id": md5,
            "source": self.module_name,
        }
        item = {
            "title": tags.build_title(),
            "origin": SongOrigin.UPLOAD,
            "file_status": FileStatus.DOWNLOADING,
            "info_status": InfoStatus.PENDING,
            "info_hint": tags.build_info_hint(),
            "external_ids": [external_id],
        }
        item.update(relations)
        try:
            return await self.save_song(item)
        except IntegrityError:
            # Another flow saved the same file since it was looked for: the database keeps one song per md5
            await self.session.rollback()
            song = await self.find_song(md5)
            if song is None:
                raise
            return song

    async def build_relations(self, tags: FileTags) -> dict[str, Any]:
        relations: dict[str, Any] = {}
        artist_ids = await self.save_artist_ids(tags.get_artists())
        if artist_ids:
            relations["artists"] = self.build_artist_entries(artist_ids)

        album_name = tags.get_album()
        if album_name is not None:
            album_artist_ids = await self.find_album_artist_ids(tags, artist_ids)
            if album_artist_ids is not None:
                relations["albums"] = await self.save_album_entries(tags, album_name, album_artist_ids)

        genre_ids = await self.save_genre_ids(tags.get_genres())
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

    async def find_album_artist_ids(self, tags: FileTags, artist_ids: list[int]) -> list[int] | None:
        # The album artists of the tags, none when they say various artists; else the first artist of the song
        album_artist_names = tags.get_album_artists()
        if album_artist_names:
            if self.has_various_name(album_artist_names):
                return []
            return await self.save_artist_ids(album_artist_names)
        if artist_ids:
            return [artist_ids[0]]
        return None

    def has_various_name(self, names: list[str]) -> bool:
        for name in names:
            if fold_for_search(name) in VARIOUS_NAMES:
                return True
        return False

    async def save_album_entries(self, tags: FileTags, album_name: str, album_artist_ids: list[int]) -> list[dict[str, Any]]:
        album_id = await self.find_album_id(album_name, album_artist_ids)
        if album_id is None:
            album_item = {
                "name": album_name,
                "artist_ids": album_artist_ids,
                "year": tags.get_year(),
            }
            albums = await self.album_service.save([album_item])
            album_id = albums[0].id
        album_entry = {
            "album_id": album_id,
            "disc": tags.get_disc(),
            "track": tags.get_track(),
            "is_primary": True,
        }
        return [album_entry]

    async def find_album_id(self, album_name: str, album_artist_ids: list[int]) -> int | None:
        # The oldest album of that folded name whose first artist is the first of the tags; none of them is various
        # artists
        first_artist_id = None
        if album_artist_ids:
            first_artist_id = album_artist_ids[0]
        for album in await self.album_service.find_albums_by_searchable_names([fold_for_search(album_name)]):
            album_first_artist_id = None
            if album.album_artists:
                album_first_artist_id = album.album_artists[0].artist_id
            if album_first_artist_id == first_artist_id:
                return album.id
        return None

    async def save_artist_ids(self, names: list[str]) -> list[int]:
        # The tags only have names: an artist of the same folded name is that artist, the oldest one, and the others are
        # made. The ids in the order of the names, without repeats
        folded_names = []
        for name in names:
            folded_names.append(fold_for_search(name))
        id_by_folded_name = {}
        if folded_names:
            for artist in await self.artist_service.find_artists_by_searchable_names(folded_names):
                id_by_folded_name.setdefault(artist.name_searchable, artist.id)

        new_names = []
        new_folded_names = []
        for name, folded_name in zip(names, folded_names):
            if folded_name not in id_by_folded_name and folded_name not in new_folded_names:
                new_names.append(name)
                new_folded_names.append(folded_name)
        if new_names:
            artists = await self.artist_service.save([{"name": name} for name in new_names])
            for folded_name, artist in zip(new_folded_names, artists):
                id_by_folded_name[folded_name] = artist.id

        ids = []
        for folded_name in folded_names:
            if id_by_folded_name[folded_name] not in ids:
                ids.append(id_by_folded_name[folded_name])
        return ids

    async def save_genre_ids(self, names: list[str]) -> list[int]:
        # GenreService keeps one genre per name itself; the ids in the order of the names, without repeats
        if not names:
            return []
        genres = await self.genre_service.save([{"name": name} for name in names])
        ids = []
        for genre in genres:
            if genre.id not in ids:
                ids.append(genre.id)
        return ids

    async def save_song(self, item: dict[str, Any]) -> Song:
        songs = await self.song_service.save([item])
        return songs[0]

    def compute_md5(self, path: Path) -> str:
        digest = hashlib.md5()
        with path.open("rb") as file:
            block = file.read(HASH_BLOCK_SIZE)
            while block:
                digest.update(block)
                block = file.read(HASH_BLOCK_SIZE)
        return digest.hexdigest()
