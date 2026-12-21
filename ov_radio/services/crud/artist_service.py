from collections.abc import Hashable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.casts.searchable import fold_for_search
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.base import Entity
from ov_radio.models.artist_external_id import ArtistExternalId
from ov_radio.repositories.artist_repository import ArtistRepository
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.ws.ws_hub import get_ws_hub


class ArtistService(BasicCrudService):
    RELATION_KEYS = ("external_ids",)
    WS_KIND = "artists"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=ArtistRepository(session))

    def build_unique_key(self, item: dict[str, Any]) -> Hashable | None:
        # One artist per folded name
        return fold_for_search(self.read_new_name(item))

    async def find_ids_by_unique_keys(self, keys: list[Hashable]) -> dict[Hashable, int]:
        artists = await self.repository.find_artists_by_searchable_names(keys)
        id_by_key = {}
        for artist in artists:
            id_by_key[artist.name_searchable] = artist.id
        return id_by_key

    async def merge_artists(self, kept_id: int, removed_id: int) -> None:
        # The songs, albums and external ids of the removed artist go to the kept one, and the removed one is deleted.
        # The rows are locked and read fresh, so the decision holds until the commit
        if kept_id == removed_id:
            raise InvalidInputError(f"Artist {kept_id} cannot be merged into itself")
        artists = await self.find_locked_by_ids([kept_id, removed_id])
        found_ids = set()
        for artist in artists:
            found_ids.add(artist.id)
        for artist_id in [kept_id, removed_id]:
            if artist_id not in found_ids:
                raise NotFoundError(f"Artist {artist_id} does not exist")

        song_ids = await self.repository.move_song_links(removed_id, kept_id)
        album_ids = await self.repository.move_album_links(removed_id, kept_id)
        await self.repository.move_external_ids(removed_id, kept_id)
        await self.repository.delete_models_by_ids([removed_id])
        await self.session.commit()
        self.announce_changes([kept_id], [removed_id])
        if song_ids:
            get_ws_hub().publish_change("songs", song_ids, [])
        if album_ids:
            get_ws_hub().publish_change("albums", album_ids, [])

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        external_ids_by_owner = self.collect_children(models, relations, "external_ids")
        await self.replace_children(external_ids_by_owner, ArtistExternalId, "artist_id")
