import httpx

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.song import Song
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.songs.album_hint import AlbumHint
from ov_radio.modules.songs.processed_songs import ProcessedSongs
from ov_radio.modules.songs.song_candidate import SongCandidate
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.files.backend_builder import get_file_service

from .clients import musicbrainz_client
from .clients.musicbrainz_client import NO_CONTACT_TEXT, MusicbrainzClient
from .clients.musicbrainz_error import MusicbrainzError
from .clients.request_pacer import RequestPacer
from .discography.discography_reader import ARTIST_KEY_TYPE, DiscographyReader
from .matching.candidate_builder import CandidateBuilder
from .matching.recording_finder import RecordingFinder
from .matching.recording_info import MUSICBRAINZ_PROVIDER
from .tagging.candidate_picker import CandidatePicker
from .tagging.pack_tagger import PackTagger
from .tagging.song_tagger import SongTagger

# MusicBrainz allows one request per second
REQUEST_INTERVAL_SECONDS = 1.2


class MusicbrainzModule(Module):
    # Identifies the songs with their MusicBrainz recording, and knows the albums of the artists and the songs of the albums
    EXTERNAL_KEYS = {
        "musicbrainz.org": {
            "key_types": {
                "recording": {
                    "entities": ["songs"],
                    "fields": ["id"],
                    "url": "https://musicbrainz.org/recording/{id}",
                },
                "release-group": {
                    "entities": ["albums"],
                    "fields": ["id"],
                    "url": "https://musicbrainz.org/release-group/{id}",
                },
                "artist": {
                    "entities": ["artists"],
                    "fields": ["id"],
                    "url": "https://musicbrainz.org/artist/{id}",
                },
                "genre": {
                    "entities": ["genres"],
                    "fields": ["id"],
                    "url": "https://musicbrainz.org/genre/{id}",
                },
            },
        },
        "spotify.com": {
            "key_types": {
                "track": {
                    "entities": ["songs"],
                    "fields": ["id"],
                    "url": "https://open.spotify.com/track/{id}",
                },
                "album": {
                    "entities": ["albums"],
                    "fields": ["id"],
                    "url": "https://open.spotify.com/album/{id}",
                },
                "artist": {
                    "entities": ["artists"],
                    "fields": ["id"],
                    "url": "https://open.spotify.com/artist/{id}",
                },
            },
            "icon": "fa-brands fa-spotify",
        },
        "youtube.com": {
            "key_types": {
                "id": {
                    "entities": ["songs"],
                    "fields": ["id"],
                    "url": "https://www.youtube.com/watch?v={id}",
                },
            },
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

    async def process_songs(self, song_ids: list[int], context: ModuleContext) -> ProcessedSongs:
        tagger = PackTagger(self.name, self.version, self.module_comments, self.pacer)
        return await tagger.tag_pack(song_ids, context.session, context.settings)

    async def find_song_candidates(self, song_id: int, written: SongHint, context: ModuleContext) -> list[SongCandidate]:
        # Nothing written searches as the tagging does; what is written replaces the title, artists and album of the song.
        # No transaction stays open while MusicBrainz answers
        contact = context.settings["contact"]
        if contact is None or contact.strip() == "":
            raise InvalidInputError(NO_CONTACT_TEXT)
        songs = await SongService(context.session).find_meta_songs([song_id])
        if not songs:
            raise ValueError(f"Song {song_id} is not one MusicBrainz may search")
        song = songs[0]
        duration = await self.measure_song_duration(song)
        await context.session.commit()
        is_written = written.title is not None or len(written.artists) > 0 or written.album is not None
        async with self.build_http_client(contact) as http_client:
            finder = RecordingFinder(MusicbrainzClient(http_client, self.pacer))
            try:
                if is_written:
                    search = await finder.search_written(song, written, duration)
                else:
                    search = await finder.search_song(song, duration)
            except MusicbrainzError as error:
                # The user asked and waits: the reason goes back to the user
                raise InvalidInputError(str(error)) from error
        return CandidateBuilder().build_candidates(search.recordings, search.chosen)

    async def list_artist_albums(self, artist_id: int, context: ModuleContext) -> list[AlbumHint]:
        # The artist by its MusicBrainz id, else by its name when MusicBrainz has one artist of that name. No transaction
        # stays open while MusicBrainz answers
        contact = self.read_contact(context)
        artists = await ArtistService(context.session).find_by_ids([artist_id])
        if not artists:
            raise NotFoundError(f"Artist {artist_id} does not exist")
        artist = artists[0]
        name = artist.name
        musicbrainz_id = None
        for external_id in artist.external_ids:
            if external_id.provider == MUSICBRAINZ_PROVIDER and external_id.key_type == ARTIST_KEY_TYPE:
                musicbrainz_id = external_id.external_id
                break
        await context.session.commit()
        async with self.build_http_client(contact) as http_client:
            reader = DiscographyReader(MusicbrainzClient(http_client, self.pacer), self.name)
            if musicbrainz_id is None:
                musicbrainz_id = await reader.find_artist_id(name)
                if musicbrainz_id is None:
                    return []
            return await reader.list_artist_albums(musicbrainz_id)

    async def list_album_songs(self, album: AlbumHint, context: ModuleContext) -> list[SongHint]:
        # The album by its MusicBrainz id, else by its name and its artists
        contact = self.read_contact(context)
        await context.session.commit()
        async with self.build_http_client(contact) as http_client:
            reader = DiscographyReader(MusicbrainzClient(http_client, self.pacer), self.name)
            return await reader.list_album_songs(album)

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        # Every id of the keys of this module is the plain id of the service
        return values["id"]

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        return {"id": external_id}

    async def pick_song_candidate(self, song_id: int, candidate: SongCandidate, context: ModuleContext) -> None:
        # Locked until it is saved, so the song is decided as it is now. A variant cannot have the recording of its
        # original, that one is the original's: the info is read now and written without the ids, and the song is left
        # TAGGED
        songs = await SongService(context.session).find_locked_by_ids([song_id])
        if not songs or songs[0].deleted_at is not None:
            raise NotFoundError(f"Song {song_id} does not exist")
        song = songs[0]
        if song.block_meta:
            raise InvalidInputError(f"Song {song_id} has its metadata blocked")
        if song.variant is not None:
            await self.tag_variant(song, candidate, context)
            return
        await CandidatePicker(context.session).pick_recording(song, candidate.provider, candidate.key_type,
                                                             candidate.external_id)

    # endregion

    async def tag_variant(self, song: Song, candidate: SongCandidate, context: ModuleContext) -> None:
        session = context.session
        recording_id = CandidatePicker(session).read_recording_id(candidate.provider, candidate.key_type,
                                                                  candidate.external_id)
        contact = context.settings["contact"]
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
        tagger = SongTagger(session, self.name, context.settings["merge_songs"], self.module_comments)
        await tagger.save_infos({song_id: info})

    def read_contact(self, context: ModuleContext) -> str:
        contact = context.settings["contact"]
        if contact is None or contact.strip() == "":
            raise InvalidInputError(NO_CONTACT_TEXT)
        return contact

    def build_http_client(self, contact: str) -> httpx.AsyncClient:
        return musicbrainz_client.build_http_client(self.version, contact)

    async def measure_song_duration(self, song: Song) -> float | None:
        # A song without its file is searched too, only its length is not matched. Neither is the one of a variant: a
        # nightcore is shorter than its original
        if song.file is None or song.variant is not None:
            return None
        try:
            return await get_file_service().measure_duration(song.file)
        except FileNotFoundError:
            return None
