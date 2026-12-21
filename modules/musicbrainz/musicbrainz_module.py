from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.song import Song
from ov_radio.modules.module import Module
from ov_radio.modules.songs.song_candidate import SongCandidate
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.files.backend_builder import get_file_service

from .clients import musicbrainz_client
from .clients.musicbrainz_client import NO_CONTACT_TEXT, MusicbrainzClient
from .clients.musicbrainz_error import MusicbrainzError
from .clients.request_pacer import RequestPacer
from .matching.candidate_builder import CandidateBuilder
from .matching.recording_finder import RecordingFinder
from .tagging.candidate_picker import CandidatePicker
from .tagging.pack_tagger import PackTagger
from .tagging.song_tagger import SongTagger

# MusicBrainz allows one request per second
REQUEST_INTERVAL_SECONDS = 1.2


class MusicbrainzModule(Module):
    # Identifies the songs with their MusicBrainz recording
    EXTERNAL_KEYS = {
        "musicbrainz.org": {
            "patterns": [
                "^https?://(?:www\\.)?musicbrainz\\.org/(?P<kind>recording|release-group|release|artist|genre)/(?P<id>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:[/?#].*)?$",
            ],
            "url": "https://musicbrainz.org/{kind}/{id}",
        },
        "spotify.com": {
            "patterns": [
                "^https?://open\\.spotify\\.com/(?:intl-[a-z-]+/)?(?P<kind>track|album|artist)/(?P<id>[0-9A-Za-z]{22})(?:[/?#].*)?$",
            ],
            "url": "https://open.spotify.com/{kind}/{id}",
            "icon": "fa-brands fa-spotify",
        },
        "youtube.com": {
            "patterns": [
                "^https?://(?:www\\.|m\\.|music\\.)?youtube\\.com/watch\\?(?:.*&)?v=(?P<id>[A-Za-z0-9_-]{11})(?:[&#].*)?$",
                "^https?://youtu\\.be/(?P<id>[A-Za-z0-9_-]{11})(?:[/?#].*)?$",
                "^https?://(?:www\\.)?youtube\\.com/shorts/(?P<id>[A-Za-z0-9_-]{11})(?:[/?#].*)?$",
            ],
            "url": "https://www.youtube.com/watch?v={id}",
            "icon": "fa-brands fa-youtube",
        },
    }

    def __init__(self) -> None:
        # Lives as long as the module, so the requests of all the packs keep the interval
        self.pacer = RequestPacer(REQUEST_INTERVAL_SECONDS)

    # region Module

    async def register_module_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(self.name + ".contact", "string", None, {})
        await setting_service.register(self.name + ".merge_songs", "bool", True, {})

    async def process_songs(
        self,
        song_ids: list[int],
        session: AsyncSession,
        settings: dict[str, Any],
    ) -> dict[int, str]:
        tagger = PackTagger(self.name, self.version, self.module_comments, self.pacer)
        return await tagger.tag_pack(song_ids, session, settings)

    async def find_song_candidates(
        self,
        song: Song,
        settings: dict[str, Any],
    ) -> list[SongCandidate]:
        contact = settings["contact"]
        if contact is None or contact.strip() == "":
            raise InvalidInputError(NO_CONTACT_TEXT)
        duration = await self.measure_song_duration(song)
        async with self.build_http_client(contact) as http_client:
            finder = RecordingFinder(MusicbrainzClient(http_client, self.pacer))
            try:
                search = await finder.search_song(song, duration)
            except MusicbrainzError as error:
                # The user asked and waits: the reason goes back to the user
                raise InvalidInputError(str(error)) from error
        return CandidateBuilder().build_candidates(search.recordings, search.chosen)

    async def pick_song_candidate(
        self,
        song: Song,
        provider: str,
        external_id: str,
        session: AsyncSession,
        settings: dict[str, Any],
    ) -> None:
        # A variant cannot have the recording of its original, that one is the original's: the info is read now and
        # written without the ids, and the song is left TAGGED
        if song.variant is not None:
            await self.tag_variant(song, provider, external_id, session, settings)
            return
        await CandidatePicker(session).pick_recording(song, provider, external_id)

    # endregion

    async def tag_variant(
        self,
        song: Song,
        provider: str,
        external_id: str,
        session: AsyncSession,
        settings: dict[str, Any],
    ) -> None:
        recording_id = CandidatePicker(session).read_recording_id(provider, external_id)
        contact = settings["contact"]
        if contact is None or contact.strip() == "":
            raise InvalidInputError(NO_CONTACT_TEXT)
        song_id = song.id
        # No lock is held while MusicBrainz answers; the tagger locks the song again and skips it if it was blocked
        await session.commit()
        async with self.build_http_client(contact) as http_client:
            finder = RecordingFinder(MusicbrainzClient(http_client, self.pacer))
            try:
                info = await finder.read_recording_info(recording_id)
            except MusicbrainzError as error:
                # The user asked and waits: the reason goes back to the user
                raise InvalidInputError(str(error)) from error
        tagger = SongTagger(session, self.name, settings["merge_songs"], self.module_comments)
        await tagger.save_infos({song_id: info})

    def build_http_client(self, contact: str) -> httpx.AsyncClient:
        return musicbrainz_client.build_http_client(self.version, contact)

    async def measure_song_duration(self, song: Song) -> int | None:
        # A song without its file is searched too, only its length is not matched. Neither is the one of a variant: a
        # nightcore is shorter than its original
        if song.file is None or song.variant is not None:
            return None
        try:
            return await get_file_service().measure_duration(song.file)
        except FileNotFoundError:
            return None
