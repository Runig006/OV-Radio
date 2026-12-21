from collections.abc import Hashable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.base import Entity
from ov_radio.models.base import utc_now
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.song import Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.repositories.song_repository import SongRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.ws.ws_hub import get_ws_hub


class SongService(BasicCrudService):
    # artists and albums: objects with id and is_primary; genre_ids: ids only, in credit order
    RELATION_KEYS = ("artists", "genre_ids", "albums", "external_ids")
    WS_KIND = "songs"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=SongRepository(session))

    async def find_songs_by_external_ids(self, provider: str, key_type: str, external_ids: list[str]) -> list[Song]:
        return await self.repository.find_songs_by_external_ids(provider, key_type, external_ids)

    async def find_meta_songs(self, ids: list[int]) -> list[Song]:
        # The songs a metadata module may write into: not deleted and not blocked by the user
        return await self.repository.find_meta_detailed_models_by_ids(ids)

    async def find_song_ids_by_file_status(self, file_status: int) -> list[int]:
        return await self.repository.find_song_ids_by_file_status(file_status)

    # region Reuse by external id

    def build_unique_key(self, item: dict[str, Any]) -> Hashable | None:
        # Two new songs with the same first external id are one row
        if not item.get("external_ids"):
            return None
        first_external_id = item["external_ids"][0]
        return (first_external_id["provider"], first_external_id["key_type"], first_external_id["external_id"])

    async def fill_existing_ids(self, items: list[dict[str, Any]]) -> None:
        # A new song with an external id some song already has, deleted or not, is that song, untouched: the first one in
        # the order of its external ids
        song_id_by_triple = await self.find_song_ids_by_external_id_triples(items)
        for item in items:
            if "id" in item:
                continue
            song_id = self.find_existing_song_id(item, song_id_by_triple)
            if song_id is not None:
                self.keep_existing_row(item, song_id)

    def find_existing_song_id(self, item: dict[str, Any], song_id_by_triple: dict[tuple[str, str, str], int]) -> int | None:
        for external_id in item.get("external_ids", []):
            triple = (external_id["provider"], external_id["key_type"], external_id["external_id"])
            if triple in song_id_by_triple:
                return song_id_by_triple[triple]
        return None

    async def find_song_ids_by_external_id_triples(self, items: list[dict[str, Any]]) -> dict[tuple[str, str, str], int]:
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

    # endregion

    async def delete(self, ids: list[int]) -> None:
        # Soft delete: the rows and external ids stay, the file goes to trash through the change tracker
        songs = await self.repository.find_models_by_ids(ids, for_update=True)
        deleted_at = utc_now()
        for song in songs:
            song.deleted_at = deleted_at
            song.file = None
        playlist_ids = await self.repository.find_playlist_ids_by_song_ids(ids)
        await self.repository.delete_children_of(PlaylistSong, "song_id", ids)
        await self.session.flush()
        await self.session.commit()
        self.announce_changes([], ids)
        # The playlists that had them lost those entries
        if playlist_ids:
            get_ws_hub().publish_change("playlists", playlist_ids, [])

    async def merge_songs(self, kept_id: int, removed_id: int) -> None:
        # The external ids and the playlist places of the removed song go to the kept one; the removed one is deleted
        # like delete does. The rows are locked and read fresh, so the decision holds until the commit
        songs = await self.find_locked_by_ids([kept_id, removed_id])
        songs_by_id = {}
        for song in songs:
            songs_by_id[song.id] = song
        for song_id in [kept_id, removed_id]:
            if song_id not in songs_by_id:
                raise NotFoundError(f"Song {song_id} does not exist")

        # Read before the entries move, so the playlists of the removed song are the ones that change
        playlist_ids = await self.repository.find_playlist_ids_by_song_ids([removed_id])
        await self.repository.move_external_ids(removed_id, kept_id)
        await self.repository.move_playlist_entries(removed_id, kept_id)

        removed = songs_by_id[removed_id]
        removed.deleted_at = utc_now()
        removed.file = None
        await self.session.flush()
        await self.session.commit()
        self.announce_changes([kept_id], [removed_id])
        if playlist_ids:
            get_ws_hub().publish_change("playlists", playlist_ids, [])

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

