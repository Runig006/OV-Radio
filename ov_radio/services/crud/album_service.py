from collections.abc import Hashable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.album_artist import AlbumArtist
from ov_radio.models.base import Entity
from ov_radio.models.album_external_id import AlbumExternalId
from ov_radio.repositories.album_repository import AlbumRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService


class AlbumService(BasicCrudService):
    # artist_ids: ids only, in credit order; none is various artists
    RELATION_KEYS = ("artist_ids", "external_ids")
    WS_KIND = "albums"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=AlbumRepository(session))

    def build_unique_key(self, item: dict[str, Any]) -> Hashable | None:
        # One album per first artist and folded name: two artists can have an album with the same name, and
        # various artists (no artist) is one key of its own
        first_artist_id = None
        if item.get("artist_ids"):
            first_artist_id = item["artist_ids"][0]
        return (first_artist_id, fold_for_search(self.read_new_name(item)))

    async def find_ids_by_unique_keys(self, keys: list[Hashable]) -> dict[Hashable, int]:
        names = [key[1] for key in keys]
        albums = await self.repository.find_albums_by_searchable_names(names)
        id_by_key = {}
        for album in albums:
            first_artist_id = None
            if album.album_artists:
                first_artist_id = album.album_artists[0].artist_id
            id_by_key[(first_artist_id, album.name_searchable)] = album.id
        return id_by_key

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        artist_links_by_album = self.collect_links(models, relations, "artist_ids", "artist_id")
        await self.replace_children(artist_links_by_album, AlbumArtist, "album_id")
        external_ids_by_owner = self.collect_children(models, relations, "external_ids")
        await self.replace_children(external_ids_by_owner, AlbumExternalId, "album_id")
