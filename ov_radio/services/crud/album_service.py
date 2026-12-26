from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.album_artist import AlbumArtist
from ov_radio.database.base import Entity
from ov_radio.models.album_external_id import AlbumExternalId
from ov_radio.models.album_song import AlbumSong
from ov_radio.repositories.album_repository import AlbumRepository
from ov_radio.services.crud.mergeable_crud_service import EXTERNAL_ID_KEY, MergeableCrudService
from ov_radio.services.ws.ws_hub import get_ws_hub


class AlbumService(MergeableCrudService):
    # artist_ids: ids only, in credit order; none is various artists
    RELATION_KEYS = ("artist_ids", "external_ids")
    WS_KIND = "albums"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=AlbumRepository(session))

    async def find_albums_by_searchable_names(self, names: list[str]) -> list[Entity]:
        return await self.repository.find_albums_by_searchable_names(names)

    async def find_albums_by_external_ids(self, provider: str, key_type: str, external_ids: list[str]) -> list[Entity]:
        return await self.repository.find_albums_by_external_ids(provider, key_type, external_ids)

    async def find_albums_by_artist_id(self, artist_id: int) -> list[Entity]:
        return await self.repository.find_albums_by_artist_id(artist_id)

    async def merge(self, into_id: int, ids: list[int]) -> None:
        # Every album of ids goes into the one of into_id in one transaction: their songs with their disc and track, the
        # artists into has not after its own, their external ids and their names as aliases; the cover and the year when
        # into has none. Then they are deleted
        into, removed = await self.lock_merge_rows(into_id, ids)
        removed_ids = [album.id for album in removed]
        song_ids = await self.repository.move_children(AlbumSong, "album_id", removed_ids, into_id, "song_id",
                                                       keeps_primary=True)
        await self.repository.move_children(AlbumArtist, "album_id", removed_ids, into_id, "artist_id",
                                            appends_sort=True)
        await self.repository.move_children(AlbumExternalId, "album_id", removed_ids, into_id, EXTERNAL_ID_KEY)
        await self.repository.move_not_duplicates(removed_ids, into_id)
        self.merge_aliases(into, removed)
        for album in removed:
            if into.cover is None and album.cover is not None:
                into.cover = album.cover
            if into.year is None and album.year is not None:
                into.year = album.year
        await self.repository.delete_models_by_ids(removed_ids)
        await self.session.commit()
        self.announce_changes([into_id], removed_ids)
        if song_ids:
            get_ws_hub().publish_change("songs", sorted(set(song_ids)), [])

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        self.check_new_names(items)

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        artist_links_by_album = self.collect_links(models, relations, "artist_ids", "artist_id")
        await self.replace_children(artist_links_by_album, AlbumArtist, "album_id")
        external_ids_by_owner = self.collect_children(models, relations, "external_ids")
        await self.replace_children(external_ids_by_owner, AlbumExternalId, "album_id")
