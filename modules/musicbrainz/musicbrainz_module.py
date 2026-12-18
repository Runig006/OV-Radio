from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.song import InfoStatus, Song
from ov_radio.modules.module import Module
from ov_radio.modules.module_log import LogSeverity, log
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService

from .clients.musicbrainz_client import MusicbrainzClient
from .clients.musicbrainz_down_error import MusicbrainzDownError
from .clients.musicbrainz_error import MusicbrainzError
from .clients.request_pacer import RequestPacer
from .matching.recording_finder import RecordingFinder
from .tagging.pack_result import PackResult
from .tagging.song_tagger import SongTagger

# MusicBrainz allows one request per second
REQUEST_INTERVAL_SECONDS = 1.2
NO_CONTACT_TEXT = "The contact setting is empty: MusicBrainz asks for a website or an e-mail"


class MusicbrainzModule(Module):
    # Identifies the songs with their MusicBrainz recording. It only saves what it finds; a song it is not sure of
    # keeps its info and gets a doubt saying why
    def __init__(self) -> None:
        # Lives as long as the module, so the requests of all the packs keep the interval
        self.pacer = RequestPacer(REQUEST_INTERVAL_SECONDS)

    async def register_module_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(self.name + ".contact", "string", None, {})
        await setting_service.register(self.name + ".merge_songs", "bool", True, {})

    def build_http_client(self, contact: str) -> httpx.AsyncClient:
        headers = {
            "User-Agent": f"OV-Radio/{self.version} ( {contact} )",
        }
        return httpx.AsyncClient(headers=headers, timeout=30, follow_redirects=True)

    async def process_songs(
        self,
        song_ids: list[int],
        session: AsyncSession,
        settings: dict[str, Any],
    ) -> dict[int, str]:
        songs = await self.find_pending_songs(song_ids, session)
        if not songs:
            return {}
        # No transaction stays open while the internet answers; the objects keep their values
        await session.commit()

        contact = settings["contact"]
        if self.is_blank(contact):
            return await self.fail_without_contact(songs, session, settings)
        result = await self.identify_pack(songs, contact)
        await self.save_pack(result, session, settings)
        return result.error_by_song_id

    async def find_pending_songs(self, song_ids: list[int], session: AsyncSession) -> list[Song]:
        # The songs already tagged are done; the others, unsure ones included, are searched again. Blocked ones are skipped
        songs = await SongService(session).find_by_ids(song_ids)
        pending_songs = []
        for song in songs:
            if song.deleted_at is not None or song.block_meta:
                continue
            if song.info_status == InfoStatus.TAGGED:
                continue
            pending_songs.append(song)
        return pending_songs

    def is_blank(self, contact: str | None) -> bool:
        return contact is None or contact.strip() == ""

    async def fail_without_contact(
        self,
        songs: list[Song],
        session: AsyncSession,
        settings: dict[str, Any],
    ) -> dict[int, str]:
        error_by_song_id: dict[int, str] = {}
        for song in songs:
            error_by_song_id[song.id] = NO_CONTACT_TEXT
        tagger = SongTagger(session, self.name, settings["merge_songs"])
        await tagger.save_failures(error_by_song_id)
        return error_by_song_id

    async def identify_pack(self, songs: list[Song], contact: str) -> PackResult:
        async with self.build_http_client(contact) as http_client:
            return await self.identify_songs(songs, http_client)

    async def identify_songs(self, songs: list[Song], http_client: httpx.AsyncClient) -> PackResult:
        result = PackResult()
        finder = RecordingFinder(MusicbrainzClient(http_client, self.pacer))
        for position, song in enumerate(songs):
            try:
                info, text = await finder.find_recording(song)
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

    async def save_pack(self, result: PackResult, session: AsyncSession, settings: dict[str, Any]) -> None:
        tagger = SongTagger(session, self.name, settings["merge_songs"])
        if result.infos_by_song_id:
            await tagger.save_infos(result.infos_by_song_id)
        if result.doubts_by_song_id:
            await tagger.save_doubts(result.doubts_by_song_id)
        if result.error_by_song_id:
            await tagger.save_failures(result.error_by_song_id)
