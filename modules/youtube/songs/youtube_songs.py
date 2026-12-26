from collections.abc import AsyncIterator

from sqlalchemy.exc import IntegrityError

from ov_radio.models.song import FileStatus, InfoStatus, Song
from ov_radio.modules.errors.module_blocked_error import ModuleBlockedError
from ov_radio.modules.access.module_comment_access import ModuleCommentAccess
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_log import LogSeverity, log, log_exception
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backend_builder import get_file_service

from ..audio.silence_cutter import SilenceCutter
from ..ytdlp.ytdlp_client import YtdlpClient
from .youtube_entry import TITLE_MAX_LENGTH, YoutubeEntry

# Provider and key type of the external ids of the videos
PROVIDER = "youtube.com"
KEY_TYPE = "id"


class YoutubeSongs:
    # The songs of one source, in its order. A video the database knows comes as it is; a new one is saved and
    # downloaded, and one that failed or was asked to download again is downloaded again. A song the user deleted is
    # left out. No transaction stays open while YouTube answers: every read ends its own, and a save commits

    def __init__(self, client: YtdlpClient, context: ModuleContext, module_name: str,
                 module_comments: ModuleCommentAccess) -> None:
        self.client = client
        self.context = context
        self.session = context.session
        self.song_service = SongService(context.session)
        self.settings = context.settings
        self.module_name = module_name
        self.module_comments = module_comments
        self.silence_cutter = SilenceCutter()

    async def iterate_songs(self, url: str, origin: int, hint: SongHint | None) -> AsyncIterator[tuple[Song, bool]]:
        # The hint names the new song of the video it has the id of, instead of what YouTube says of it
        log(LogSeverity.INFO, f"Reading {url}")
        async for entry in self.client.iterate_entries(url, self.context):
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
                song = await self.reserve_song(entry, video_id, origin, self.find_video_hint(hint, video_id))
                is_reserved = song.file_status == FileStatus.DOWNLOADING

            if song.deleted_at is not None:
                continue
            # Only a song this run staged is for meta; a known one or a failed download is not
            is_downloaded = False
            if is_reserved or (song.file_status in (FileStatus.FAILED, FileStatus.REQUESTED)
                               and entry.is_available()):
                song = await self.download_song(song, video_id)
                if song is None:
                    continue
                is_downloaded = song.file_status == FileStatus.PENDING
            yield song, is_downloaded

    def find_video_hint(self, hint: SongHint | None, video_id: str) -> SongHint | None:
        if hint is None:
            return None
        for external_id in hint.external_ids:
            if external_id.provider == PROVIDER and external_id.key_type == KEY_TYPE and external_id.external_id == video_id:
                return hint
        return None

    async def find_video_songs(self, song_ids: list[int]) -> dict[str, Song]:
        # The songs of the ids that have the external id of a video, by that video id and in the order of the ids; one read.
        # A song that does not exist any more or one the user deleted is left out
        songs_by_id = {}
        for song in await self.song_service.find_by_ids(song_ids):
            songs_by_id[song.id] = song
        song_by_video_id = {}
        for song_id in song_ids:
            if song_id not in songs_by_id:
                continue
            song = songs_by_id[song_id]
            if song.deleted_at is not None:
                continue
            for external_id in song.external_ids:
                if external_id.provider == PROVIDER and external_id.key_type == KEY_TYPE:
                    song_by_video_id[external_id.external_id] = song
                    break
        return song_by_video_id

    async def iterate_song_ids(self, song_by_video_id: dict[str, Song]) -> AsyncIterator[tuple[Song, bool]]:
        # The songs are downloaded whatever their file_status, because the module was asked to. One that fails is saved
        # FAILED by download_song and comes with False; only a refusal of the whole service raises. The last songs of a pack
        # wait for minutes, so each is read again before its download: expired first, or the session would answer the old
        # row. One deleted or sent to the trash meanwhile is left out
        song_id_by_video_id = {}
        for video_id, song in song_by_video_id.items():
            song_id_by_video_id[video_id] = song.id
        for video_id, song_id in song_id_by_video_id.items():
            self.session.expire(song_by_video_id[video_id])
            songs = await self.song_service.find_by_ids([song_id])
            await self.session.commit()
            if not songs or songs[0].deleted_at is not None:
                continue
            song = await self.download_song(songs[0], video_id)
            if song is None:
                continue
            yield song, song.file_status == FileStatus.PENDING

    async def find_song(self, video_id: str) -> Song | None:
        songs = await self.song_service.find_songs_by_external_ids(PROVIDER, KEY_TYPE, [video_id])
        await self.session.commit()
        if not songs:
            return None
        return songs[0]

    async def reserve_song(self, entry: YoutubeEntry, video_id: str, origin: int, hint: SongHint | None) -> Song:
        # Named by the hint when there is one, else by what YouTube says of the video; a long title is cut as YouTube's is
        if hint is not None:
            title = hint.title[:TITLE_MAX_LENGTH]
            variant = hint.variant
            info_hint = hint.to_info_hint()
        else:
            title = entry.build_title()
            variant = entry.build_variant()
            info_hint = entry.build_info_hint()
        external_id = {
            "provider": PROVIDER,
            "key_type": KEY_TYPE,
            "external_id": video_id,
            "source": self.module_name,
        }
        item = {
            "title": title,
            "variant": variant,
            "origin": origin,
            "file_status": FileStatus.DOWNLOADING,
            "info_status": InfoStatus.PENDING,
            "info_hint": info_hint,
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

    async def download_song(self, song: Song, video_id: str) -> Song | None:
        # A video of a source that fails fails only its song; None when the song was deleted while it was downloaded.
        # YouTube refusing everything (it takes us for a bot) fails every video the same way, so that one stops the source
        song_id = song.id
        try:
            return await self.fetch_song(song, video_id)
        except ModuleBlockedError:
            log(LogSeverity.WARNING, f"Video {video_id}: YouTube refuses the calls, the source stops")
            raise
        except Exception:
            log_exception(f"Video {video_id} failed")
            songs = await self.song_service.find_by_ids([song_id])
            await self.session.commit()
            if not songs:
                return None
            return songs[0]

    async def fetch_song(self, song: Song, video_id: str) -> Song:
        # DOWNLOADING while it works, then PENDING with the file in staging and the comment of the module gone, and without
        # the gain of the audio it had; a failure
        # leaves it FAILED with the error as that comment, and is raised. With cut_silence the silence at the start and at
        # the end goes before staging. A refusal of the whole service is no failure of the song: it stays REQUESTED, with the
        # error as the comment, and the download is asked again when the block ends
        if song.file_status != FileStatus.DOWNLOADING:
            await self.save_file_status(song.id, FileStatus.DOWNLOADING)
        log(LogSeverity.INFO, f"Downloading video {video_id} for song {song.id}")
        try:
            path = await self.client.download_audio(video_id, self.context)
            if self.settings["cut_silence"]:
                path = await self.silence_cutter.cut(path)
            file_ref = await get_file_service().stage(path)
        except Exception as error:
            error_text = str(error)
            if not error_text:
                error_text = type(error).__name__
            file_status = FileStatus.FAILED
            if isinstance(error, ModuleBlockedError):
                file_status = FileStatus.REQUESTED
            item = {
                "id": song.id,
                "file_status": file_status,
                "module_comments": self.module_comments.build_module_comments(song, error_text),
            }
            await self.song_service.save([item])
            raise

        log(LogSeverity.INFO, f"Video {video_id} downloaded: {file_ref}")
        item = {
            "id": song.id,
            "file": file_ref,
            "file_status": FileStatus.PENDING,
            "replaygain_track_gain": None,
            "replaygain_track_peak": None,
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
