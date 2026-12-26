from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import Entity
from ov_radio.models.album_artist import AlbumArtist
from ov_radio.models.artist_external_id import ArtistExternalId
from ov_radio.models.artist_song import ArtistSong
from ov_radio.repositories.artist_repository import ArtistRepository
from ov_radio.services.crud.mergeable_crud_service import EXTERNAL_ID_KEY, MergeableCrudService
from ov_radio.services.ws.ws_hub import get_ws_hub


class ArtistService(MergeableCrudService):
    RELATION_KEYS = ("external_ids",)
    WS_KIND = "artists"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=ArtistRepository(session))

    async def find_artists_by_searchable_names(self, names: list[str]) -> list[Entity]:
        return await self.repository.find_artists_by_searchable_names(names)

    async def find_artists_by_external_ids(self, provider: str, key_type: str, external_ids: list[str]) -> list[Entity]:
        return await self.repository.find_artists_by_external_ids(provider, key_type, external_ids)

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        self.check_new_names(items)

    async def merge(self, into_id: int, ids: list[int]) -> None:
        # Every artist of ids goes into the one of into_id in one transaction: their songs, albums and external ids, and
        # their names as aliases; the image when into has none. Then they are deleted
        into, removed = await self.lock_merge_rows(into_id, ids)
        removed_ids = [artist.id for artist in removed]
        song_ids = await self.repository.move_children(ArtistSong, "artist_id", removed_ids, into_id, "song_id",
                                                       keeps_primary=True)
        album_ids = await self.repository.move_children(AlbumArtist, "artist_id", removed_ids, into_id, "album_id")
        await self.repository.move_children(ArtistExternalId, "artist_id", removed_ids, into_id, EXTERNAL_ID_KEY)
        await self.repository.move_not_duplicates(removed_ids, into_id)
        self.merge_aliases(into, removed)
        for artist in removed:
            if into.image is None and artist.image is not None:
                into.image = artist.image
        await self.repository.delete_models_by_ids(removed_ids)
        await self.session.commit()
        self.announce_changes([into_id], removed_ids)
        if song_ids:
            get_ws_hub().publish_change("songs", sorted(set(song_ids)), [])
        if album_ids:
            get_ws_hub().publish_change("albums", sorted(set(album_ids)), [])

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        external_ids_by_owner = self.collect_children(models, relations, "external_ids")
        await self.replace_children(external_ids_by_owner, ArtistExternalId, "artist_id")
