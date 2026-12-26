from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.song import InfoStatus, Song
from ov_radio.modules.access.module_comment_access import ModuleCommentAccess
from ov_radio.modules.module_log import LogSeverity, log
from ov_radio.modules.songs.processed_songs import ProcessedSongs
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backend_builder import get_file_service

from ..clients.musicbrainz_client import NO_CONTACT_TEXT, MusicbrainzClient, build_http_client
from ..clients.musicbrainz_down_error import MusicbrainzDownError
from ..clients.musicbrainz_error import MusicbrainzError
from ..clients.request_pacer import RequestPacer
from ..matching.recording_finder import RecordingFinder, find_given_recording_id
from ..matching.recording_info import RecordingInfo
from .pack_result import PackResult
from .song_tagger import SongTagger


class PackTagger:
    # Identifies the songs of a pack with their MusicBrainz recording. It only saves what it finds; a song it is not sure
    # of keeps its info and gets a doubt saying why
    def __init__(self, name: str, version: str, module_comments: ModuleCommentAccess, pacer: RequestPacer) -> None:
        self.name = name
        self.version = version
        self.module_comments = module_comments
        self.pacer = pacer

    # region Pack

    async def tag_pack(self, song_ids: list[int], session: AsyncSession, settings: dict[str, Any]) -> ProcessedSongs:
        songs = await self.find_pending_songs(song_ids, session)
        if not songs:
            return ProcessedSongs(failed={}, merged={})
        # No transaction stays open while the internet answers; the objects keep their values
        await session.commit()

        contact = settings["contact"]
        if self.is_blank(contact):
            raise RuntimeError(NO_CONTACT_TEXT)
        result = await self.identify_pack(songs, contact)
        merged = await self.save_pack(result, session, settings)
        return ProcessedSongs(failed=result.error_by_song_id, merged=merged)

    async def find_pending_songs(self, song_ids: list[int], session: AsyncSession) -> list[Song]:
        # The songs already tagged are done; the others, unsure ones included, are searched again
        songs = await SongService(session).find_meta_songs(song_ids)
        pending_songs = []
        for song in songs:
            if song.info_status == InfoStatus.TAGGED:
                continue
            pending_songs.append(song)
        return pending_songs

    def is_blank(self, contact: str | None) -> bool:
        return contact is None or contact.strip() == ""

    async def save_pack(self, result: PackResult, session: AsyncSession, settings: dict[str, Any]) -> dict[int, int]:
        # The songs merged into another one, by id, with the one that stays
        tagger = SongTagger(session, self.name, settings["merge_songs"], self.module_comments)
        merged = {}
        if result.infos_by_song_id:
            merged = await tagger.save_infos(result.infos_by_song_id)
        if result.doubts_by_song_id:
            await tagger.save_doubts(result.doubts_by_song_id)
        if result.error_by_song_id:
            await tagger.save_failures(result.error_by_song_id)
        return merged

    # endregion

    # region Identify

    async def identify_pack(self, songs: list[Song], contact: str) -> PackResult:
        async with self.build_http_client(contact) as http_client:
            return await self.identify_songs(songs, http_client)

    def build_http_client(self, contact: str) -> httpx.AsyncClient:
        return build_http_client(self.version, contact)

    async def identify_songs(self, songs: list[Song], http_client: httpx.AsyncClient) -> PackResult:
        result = PackResult()
        finder = RecordingFinder(MusicbrainzClient(http_client, self.pacer))
        for position, song in enumerate(songs):
            try:
                info, text = await self.identify_song(song, finder)
            except FileNotFoundError as error:
                # The file may be moved by the placement right now: that song fails and comes back with its new ref
                log(LogSeverity.WARNING, f"Song {song.id} failed: {error}")
                result.error_by_song_id[song.id] = str(error)
                continue
            except MusicbrainzDownError as error:
                log(LogSeverity.WARNING, f"Song {song.id} failed: {error}")
                for failed in songs[position:]:
                    result.error_by_song_id[failed.id] = str(error)
                break
            except MusicbrainzError as error:
                log(LogSeverity.WARNING, f"Song {song.id} failed: {error}")
                result.error_by_song_id[song.id] = str(error)
                continue
            if info is not None:
                result.infos_by_song_id[song.id] = info
            else:
                result.doubts_by_song_id[song.id] = text
        return result

    async def identify_song(self, song: Song, finder: RecordingFinder) -> tuple[RecordingInfo | None, str | None]:
        # A recording given to the song, by the user or by another module, is read as it is; nothing is searched
        recording_id = find_given_recording_id(song, self.name)
        if recording_id is not None:
            return await finder.read_recording_info(recording_id), None
        # A nightcore or a sped up upload is not a recording of MusicBrainz, and its length is not the one of the
        # original: only the user can tell which original it is
        if song.variant is not None:
            return None, f"A {song.variant} version of another song: pick the original by hand"
        # duration is measured from the file of the song, never read from the database
        duration = await get_file_service().measure_duration(song.file)
        search = await finder.search_song(song, duration)
        if search.chosen is None:
            return None, search.failure + "; search it by hand"
        return await finder.read_recording_info(search.chosen["id"]), None

    # endregion
