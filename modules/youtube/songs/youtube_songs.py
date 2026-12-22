from collections.abc import AsyncIterator
from pathlib import Path
from typing import Any

from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.song import FileStatus, InfoStatus, Song
from ov_radio.modules.access.module_comment_access import ModuleCommentAccess
from ov_radio.modules.module_log import LogSeverity, log, log_exception
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backend_builder import get_file_service

from ..audio.silence_cutter import SilenceCutter
from ..ytdlp.ytdlp_client import YtdlpClient
from ..ytdlp.ytdlp_sign_in_error import YtdlpSignInError
from .youtube_entry import YoutubeEntry

# Provider and key type of the external ids of the videos
PROVIDER = "youtube.com"
KEY_TYPE = "id"


class YoutubeSongs:
    # The songs of one source, in its order. A video the database knows comes as it is; a new one is saved and
    # downloaded, and one that failed or was asked to download again is downloaded again. A song the user deleted is
    # left out

    def __init__(self, client: YtdlpClient, session: AsyncSession, cache_dir: Path, settings: dict[str, Any],
                 module_name: str, module_comments: ModuleCommentAccess) -> None:
        self.client = client
        self.session = session
        self.song_service = SongService(session)
        self.cache_dir = cache_dir
        self.settings = settings
        self.module_name = module_name
        self.module_comments = module_comments
        self.silence_cutter = SilenceCutter()

    async def iterate_songs(self, url: str, origin: int) -> AsyncIterator[tuple[Song, bool]]:
        log(LogSeverity.INFO, f"Reading {url}")
        async for entry in self.client.iterate_entries(url, self.settings):
            video_id = entry.get_video_id()
            if video_id is None:
                log(LogSeverity.WARNING, f"Entry without id skipped: {entry.data.get('title')}")
                continue

            # A known video, or a new one reserved now; reserving can hand back one that another flow saved meanwhile
            song = await self.find_song(video_id)
            is_reserved = False
            if song is None:
                if not entry.is_available():
                    log(LogSeverity.INFO, f"Video {video_id} is not available, skipped")
                    continue
                song = await self.reserve_song(entry, video_id, origin)
                is_reserved = song.file_status == FileStatus.DOWNLOADING

            if song.deleted_at is not None:
                continue
            # Only a song this run staged is for meta; a known one or a failed download is not
            is_downloaded = False
            if is_reserved or (song.file_status in (FileStatus.FAILED, FileStatus.REQUESTED)
                               and entry.is_available()):
                song = await self.download_song(song, video_id)
                is_downloaded = song.file_status == FileStatus.PENDING
            yield song, is_downloaded

    async def find_song(self, video_id: str) -> Song | None:
        songs = await self.song_service.find_songs_by_external_ids(PROVIDER, KEY_TYPE, [video_id])
        if not songs:
            return None
        return songs[0]

    async def reserve_song(self, entry: YoutubeEntry, video_id: str, origin: int) -> Song:
        external_id = {
            "provider": PROVIDER,
            "key_type": KEY_TYPE,
            "external_id": video_id,
            "source": self.module_name,
        }
        item = {
            "title": entry.build_title(),
            "variant": entry.build_variant(),
            "origin": origin,
            "file_status": FileStatus.DOWNLOADING,
            "info_status": InfoStatus.PENDING,
            "info_hint": entry.build_info_hint(),
            "external_ids": [external_id],
        }
        try:
            songs = await self.song_service.save([item])
        except IntegrityError:
            # Another flow saved the same video since it was looked for: the database keeps one song per video
            await self.session.rollback()
            song = await self.find_song(video_id)
            if song is None:
                raise
            return song
        return songs[0]

    async def download_song(self, song: Song, video_id: str) -> Song:
        # A video of a source that fails fails only its song. YouTube taking it for a bot fails every video the same way,
        # so that one stops the source
        try:
            return await self.fetch_song(song, video_id)
        except YtdlpSignInError:
            log(LogSeverity.ERROR, f"Video {video_id}: YouTube asks for a sign-in, the source stops")
            raise
        except Exception:
            log_exception(f"Video {video_id} failed")
            songs = await self.song_service.find_by_ids([song.id])
            return songs[0]

    async def fetch_song(self, song: Song, video_id: str) -> Song:
        # DOWNLOADING while it works, then PENDING with the file in staging and the comment of the module gone; a failure
        # leaves it FAILED with the error as that comment, and is raised. With cut_silence the silence at the start and at
        # the end goes before staging
        if song.file_status != FileStatus.DOWNLOADING:
            await self.save_file_status(song.id, FileStatus.DOWNLOADING)
        log(LogSeverity.INFO, f"Downloading video {video_id} for song {song.id}")
        try:
            path = await self.client.download_audio(video_id, self.cache_dir, self.settings)
            if self.settings["cut_silence"]:
                path = await self.silence_cutter.cut(path)
            file_ref = await get_file_service().stage(path)
        except Exception as error:
            error_text = str(error)
            if not error_text:
                error_text = type(error).__name__
            item = {
                "id": song.id,
                "file_status": FileStatus.FAILED,
                "module_comments": self.module_comments.build_module_comments(song, error_text),
            }
            await self.song_service.save([item])
            raise

        log(LogSeverity.INFO, f"Video {video_id} downloaded: {file_ref}")
        item = {
            "id": song.id,
            "file": file_ref,
            "file_status": FileStatus.PENDING,
            "module_comments": self.module_comments.build_module_comments(song, None),
        }
        songs = await self.song_service.save([item])
        return songs[0]

    async def save_file_status(self, song_id: int, file_status: int) -> Song:
        item = {
            "id": song_id,
            "file_status": file_status,
        }
        songs = await self.song_service.save([item])
        return songs[0]
