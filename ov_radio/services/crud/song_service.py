from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import Entity
from ov_radio.database.base import utc_now
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.radio_song import RadioSong
from ov_radio.models.song import Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.modules.songs.imported_song import ImportedSong
from ov_radio.repositories.song_repository import SongRepository
from ov_radio.services.crud.mergeable_crud_service import EXTERNAL_ID_KEY, MergeableCrudService
from ov_radio.services.ws.ws_hub import get_ws_hub

# Songs of an import looked up at once, so every IN stays small
BATCH_SIZE = 500


class SongService(MergeableCrudService):
    # artists and albums: objects with id and is_primary; genre_ids: ids only, in credit order
    RELATION_KEYS = ("artists", "genre_ids", "albums", "external_ids")
    WS_KIND = "songs"
    NAME_COLUMN = "title"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=SongRepository(session))

    async def find_songs_by_external_ids(self, provider: str, key_type: str, external_ids: list[str]) -> list[Song]:
        return await self.repository.find_songs_by_external_ids(provider, key_type, external_ids)

    async def find_group_song_ids(self, kind: str, group_id: int) -> list[int]:
        # Every song of an artist, an album or a genre (kind artists, albums, genres) that is not deleted, in the order a
        # radio made from it gets them
        return await self.repository.find_group_song_ids(kind, group_id)

    async def find_songs_by_title_and_artist(self, title_searchable: str, artist_searchable: str,
                                             variant: str | None) -> list[Song]:
        return await self.repository.find_songs_by_title_and_artist(title_searchable, artist_searchable, variant)

    async def find_similar_songs(self, song_ids: list[int], limit: int) -> list[Song]:
        # Random playable songs of the library like those, without them: the ones of their artists first, then the ones of
        # their genres
        ids = await self.repository.find_random_ids_with_artists_of(song_ids, limit)
        if len(ids) < limit:
            ids += await self.repository.find_random_ids_with_genres_of(song_ids, [*song_ids, *ids], limit - len(ids))
        songs_by_id = {}
        for song in await self.find_by_ids(ids):
            songs_by_id[song.id] = song
        songs = []
        for similar_id in ids:
            songs.append(songs_by_id[similar_id])
        return songs

    async def find_playlist_ids(self, song_ids: list[int]) -> list[int]:
        # The playlists that have any of the songs
        return await self.repository.find_playlist_ids_by_song_ids(song_ids)

    async def find_song_ids_in_playlists(self, song_ids: list[int]) -> set[int]:
        # The songs, of those, that a playlist has
        return await self.repository.find_playlist_song_ids(song_ids)

    async def find_meta_songs(self, ids: list[int]) -> list[Song]:
        # The songs a metadata module may write into: not deleted and not blocked by the user
        return await self.repository.find_meta_detailed_models_by_ids(ids)

    async def find_song_ids_by_md5(self, md5: str) -> list[int]:
        # The songs whose file has that md5, deleted ones too
        return await self.repository.find_song_ids_by_md5(md5)

    async def find_song_ids_by_file_status(self, file_status: int) -> list[int]:
        return await self.repository.find_song_ids_by_file_status(file_status)

    async def find_song_ids_by_external_id_triples(self, items: list[dict[str, Any]]) -> dict[tuple[str, str, str], int]:
        # The song that has each external id of the items without id, deleted ones too
        external_ids_by_provider_key_type = {}
        for item in items:
            if "id" in item:
                continue
            for external_id in item.get("external_ids", []):
                provider = external_id["provider"]
                key_type = external_id["key_type"]
                key = (provider, key_type)
                external_ids_by_provider_key_type.setdefault(key, []).append(external_id["external_id"])

        song_id_by_triple = {}
        for (provider, key_type), external_ids in external_ids_by_provider_key_type.items():
            for song_external_id in await self.repository.find_external_id_rows(provider, key_type, external_ids):
                triple = (song_external_id.provider, song_external_id.key_type, song_external_id.external_id)
                song_id_by_triple[triple] = song_external_id.song_id
        return song_id_by_triple

    async def find_current_song_ids(self, songs: list[ImportedSong]) -> list[int]:
        # The songs an import brought as they are now, each one once, in the order given: the song that has the external
        # id of each now, the one a merge took it into, else the same id. A song gone or in the trash is left out. A
        # batch at a time, with one read of external ids and one of songs each
        current_ids = []
        seen_ids = set()
        for start in range(0, len(songs), BATCH_SIZE):
            for song_id in await self.find_current_batch_ids(songs[start:start + BATCH_SIZE]):
                if song_id not in seen_ids:
                    seen_ids.add(song_id)
                    current_ids.append(song_id)
        return current_ids

    async def find_current_batch_ids(self, songs: list[ImportedSong]) -> list[int]:
        external_ids = []
        for song in songs:
            if song.external_id is not None:
                external_ids.append(song.external_id)
        item = {
            "external_ids": external_ids,
        }
        song_id_by_triple = await self.find_song_ids_by_external_id_triples([item])
        candidate_ids = []
        for song in songs:
            candidate_id = song.song_id
            if song.external_id is not None:
                triple = (song.external_id["provider"], song.external_id["key_type"], song.external_id["external_id"])
                candidate_id = song_id_by_triple.get(triple, song.song_id)
            candidate_ids.append(candidate_id)
        present_ids = set()
        for song in await self.repository.find_models_by_ids(candidate_ids):
            if song.deleted_at is None:
                present_ids.add(song.id)
        current_ids = []
        for candidate_id in candidate_ids:
            if candidate_id in present_ids:
                current_ids.append(candidate_id)
        return current_ids

    async def delete(self, ids: list[int], trash: bool) -> None:
        # trash: the rows and external ids stay, the file goes to trash through the change tracker. Not trash: the rows
        # are deleted, and their external ids, artists, albums, genres and playlist entries fall with them
        playlist_ids = await self.repository.find_playlist_ids_by_song_ids(ids)
        radio_ids = await self.repository.find_radio_ids_by_song_ids(ids)
        if trash:
            await self.trash_songs(ids)
        else:
            await self.repository.delete_models_by_ids(ids)
        await self.session.commit()
        self.announce_changes([], ids)
        # The playlists and the radios that had them lost those entries
        if playlist_ids:
            get_ws_hub().publish_change("playlists", playlist_ids, [])
        if radio_ids:
            get_ws_hub().publish_change("radios", radio_ids, [])

    async def trash_songs(self, ids: list[int]) -> None:
        songs = await self.repository.find_models_by_ids(ids, for_update=True)
        deleted_at = utc_now()
        for song in songs:
            song.deleted_at = deleted_at
            song.file = None
        await self.repository.delete_children_of(PlaylistSong, "song_id", ids)
        await self.repository.delete_children_of(RadioSong, "song_id", ids)
        await self.session.flush()

    async def merge(self, into_id: int, ids: list[int]) -> None:
        # Every song of ids goes into the one of into_id in one transaction: their external ids, their places in the
        # playlists and the radios and their titles as aliases; the cover when into has none. into keeps its file,
        # artists, albums and genres, and is permanent when any of them was. Then their rows are deleted, not sent to the
        # trash. A song in the trash is one that does not exist
        into, removed = await self.lock_merge_rows(into_id, ids)
        removed_ids = [song.id for song in removed]
        await self.repository.move_children(SongExternalId, "song_id", removed_ids, into_id, EXTERNAL_ID_KEY)
        playlist_ids = await self.repository.move_children(PlaylistSong, "song_id", removed_ids, into_id, "playlist_id")
        radio_ids = await self.repository.move_children(RadioSong, "song_id", removed_ids, into_id, "radio_id")
        await self.repository.move_not_duplicates(removed_ids, into_id)
        self.merge_aliases(into, removed)
        for song in removed:
            if into.cover is None and song.cover is not None:
                into.cover = song.cover
                song.cover = None
        into.expires_at = self.pick_merged_expiry([into] + removed)
        await self.repository.delete_models_by_ids(removed_ids)
        await self.session.commit()
        self.announce_changes([into_id], removed_ids)
        if playlist_ids:
            get_ws_hub().publish_change("playlists", sorted(set(playlist_ids)), [])
        if radio_ids:
            get_ws_hub().publish_change("radios", sorted(set(radio_ids)), [])

    def pick_merged_expiry(self, songs: list[Song]) -> datetime | None:
        # None, permanent, when any of the songs is; else the latest one
        expiries = []
        for song in songs:
            if song.expires_at is None:
                return None
            expiries.append(song.expires_at)
        return max(expiries)

    def is_mergeable(self, row: Entity) -> bool:
        return row.deleted_at is None

    def ensure_one_primary(self, entries: list[dict[str, Any]], message: str) -> None:
        # Validate one primary entry; if none, mark the first as primary
        primary_count = 0
        for entry in entries:
            if entry.get("is_primary"):
                primary_count = primary_count + 1
        if primary_count > 1:
            raise InvalidInputError(message)
        if primary_count == 0 and len(entries) > 0:
            entries[0]["is_primary"] = True

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        # One primary artist and one primary album per song; if none is sent, the first one
        for relation in relations:
            if "artists" in relation:
                self.ensure_one_primary(relation["artists"], "A song can have only one primary artist")
                counter = 0
                for artist_entry in relation["artists"]:
                    artist_entry["sort"] = counter
                    counter = counter + 1
            if "albums" in relation:
                self.ensure_one_primary(relation["albums"], "A song can have only one primary album")

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        artists_by_song = self.collect_children(models, relations, "artists")
        await self.replace_children(artists_by_song, ArtistSong, "song_id")
        genre_links_by_song = self.collect_links(models, relations, "genre_ids", "genre_id")
        await self.replace_children(genre_links_by_song, GenreSong, "song_id")
        albums_by_song = self.collect_children(models, relations, "albums")
        await self.replace_children(albums_by_song, AlbumSong, "song_id")
        external_ids_by_song = self.collect_children(models, relations, "external_ids")
        await self.replace_children(external_ids_by_song, SongExternalId, "song_id")

