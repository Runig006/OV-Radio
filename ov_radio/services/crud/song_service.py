from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.base import Entity
from ov_radio.models.base import utc_now
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.song import Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.repositories.song_repository import SongRepository
from ov_radio.services.crud.mergeable_crud_service import EXTERNAL_ID_KEY, MergeableCrudService
from ov_radio.services.ws.ws_hub import get_ws_hub


class SongService(MergeableCrudService):
    # artists and albums: objects with id and is_primary; genre_ids: ids only, in credit order
    RELATION_KEYS = ("artists", "genre_ids", "albums", "external_ids")
    WS_KIND = "songs"
    NAME_COLUMN = "title"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=SongRepository(session))

    async def find_songs_by_external_ids(self, provider: str, key_type: str, external_ids: list[str]) -> list[Song]:
        return await self.repository.find_songs_by_external_ids(provider, key_type, external_ids)

    async def find_meta_songs(self, ids: list[int]) -> list[Song]:
        # The songs a metadata module may write into: not deleted and not blocked by the user
        return await self.repository.find_meta_detailed_models_by_ids(ids)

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

    async def merge(self, into_id: int, ids: list[int]) -> None:
        # Every song of ids goes into the one of into_id in one transaction: their external ids, their places in the
        # playlists and their titles as aliases; the cover when into has none. into keeps its file, artists, albums and
        # genres. Then they are deleted like delete does. A deleted song is one that does not exist
        into, removed = await self.lock_merge_rows(into_id, ids)
        removed_ids = [song.id for song in removed]
        await self.repository.move_children(SongExternalId, "song_id", removed_ids, into_id, EXTERNAL_ID_KEY)
        playlist_ids = await self.repository.move_children(PlaylistSong, "song_id", removed_ids, into_id, "playlist_id")
        await self.repository.move_not_duplicates(removed_ids, into_id)
        self.merge_aliases(into, removed)
        deleted_at = utc_now()
        for song in removed:
            if into.cover is None and song.cover is not None:
                into.cover = song.cover
                song.cover = None
            song.deleted_at = deleted_at
            song.file = None
        await self.session.flush()
        await self.session.commit()
        self.announce_changes([into_id], removed_ids)
        if playlist_ids:
            get_ws_hub().publish_change("playlists", sorted(set(playlist_ids)), [])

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

