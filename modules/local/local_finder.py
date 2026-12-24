from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.song import CATALOG_FILE_STATUSES, FileStatus, Song
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService

# Seconds two durations of the same song may differ
DURATION_TOLERANCE_SECONDS = 5

# The songs whose file is there or on its way; FAILED and MISSING are not here
HERE_FILE_STATUSES = (*CATALOG_FILE_STATUSES, FileStatus.PENDING, FileStatus.DOWNLOADING, FileStatus.REQUESTED)

# Songs of the library the search by hand lists at most
FOUND_LIMIT = 10


class LocalFinder:
    # Finds in the library the song the app wants, only with proof: two of its external ids, or its title, first artist and
    # duration together with one external id, or alone when it is the only one that matches

    def __init__(self, session: AsyncSession):
        self.session = session
        self.song_service = SongService(session)

    async def find_song(self, wanted: Song) -> Song | None:
        counts = await self.count_triples_by_song_id(wanted)
        triple_songs = await self.find_here_songs(list(counts))
        best_song = None
        for song in triple_songs:
            if counts[song.id] < 2:
                continue
            if best_song is None or counts[song.id] > counts[best_song.id]:
                best_song = song
        if best_song is not None:
            return best_song
        text_songs = await self.find_text_songs(wanted)
        for song in text_songs:
            if song.id in counts:
                return song
        if len(text_songs) == 1:
            return text_songs[0]
        return None

    async def list_found_songs(self, wanted: Song) -> list[Song]:
        # The search of the library with the words of the title and the first artist, looser than the proofs of find_song
        # because the user confirms
        hint = SongHint.from_info_hint(wanted.info_hint)
        words = [wanted.title]
        if hint.artists:
            words.append(hint.artists[0])
        list_filter = {
            "search": " ".join(words),
            "filters": {
                "file_statuses": list(HERE_FILE_STATUSES),
            },
        }
        page = {
            "offset": 0,
            "limit": FOUND_LIMIT,
        }
        result = await self.song_service.list_models(list_filter, page)
        return result["items"]

    async def add_found_song(self, found: Song) -> Song:
        songs = await self.song_service.find_by_ids([found.id])
        if not songs:
            raise LookupError(f"Song {found.id} does not exist")
        return songs[0]

    async def count_triples_by_song_id(self, wanted: Song) -> dict[int, int]:
        # How many of the external ids of the wanted song each song of the library has
        external_ids = []
        for external_id in wanted.external_ids:
            triple = {
                "provider": external_id.provider,
                "key_type": external_id.key_type,
                "external_id": external_id.external_id,
            }
            external_ids.append(triple)
        item = {
            "external_ids": external_ids,
        }
        items = [item]
        song_id_by_triple = await self.song_service.find_song_ids_by_external_id_triples(items)
        counts: dict[int, int] = {}
        for song_id in song_id_by_triple.values():
            counts[song_id] = counts.get(song_id, 0) + 1
        return counts

    async def find_here_songs(self, song_ids: list[int]) -> list[Song]:
        songs = []
        for song in await self.song_service.find_by_ids(song_ids):
            if self.is_here(song):
                songs.append(song)
        return songs

    async def find_text_songs(self, wanted: Song) -> list[Song]:
        # The songs with its title and first artist, and the duration of the wanted one. A wanted song without title or
        # without artists in its hint has no text to look for
        hint = SongHint.from_info_hint(wanted.info_hint)
        if not wanted.title or not hint.artists:
            return []
        title_searchable = fold_for_search(wanted.title)
        artist_searchable = fold_for_search(hint.artists[0])
        matches = await self.song_service.find_songs_by_title_and_artist(title_searchable, artist_searchable, wanted.variant)
        songs = []
        for song in matches:
            if self.is_here(song) and self.has_same_duration(wanted, song):
                songs.append(song)
        return songs

    def is_here(self, song: Song) -> bool:
        return song.deleted_at is None and song.file_status in HERE_FILE_STATUSES

    def has_same_duration(self, wanted: Song, song: Song) -> bool:
        # Known on both sides, or it is not proof
        if wanted.duration is None or song.duration is None:
            return False
        return abs(wanted.duration - song.duration) <= DURATION_TOLERANCE_SECONDS
