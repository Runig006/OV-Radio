from collections.abc import Hashable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.casts.searchable import fold_for_search
from ov_radio.database.base import Entity
from ov_radio.models.genre_external_id import GenreExternalId
from ov_radio.models.genre_song import GenreSong
from ov_radio.repositories.genre_repository import GenreRepository
from ov_radio.services.crud.mergeable_crud_service import EXTERNAL_ID_KEY, MergeableCrudService
from ov_radio.services.ws.ws_hub import get_ws_hub


class GenreService(MergeableCrudService):
    RELATION_KEYS = ("external_ids",)
    WS_KIND = "genres"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=GenreRepository(session))

    async def merge(self, into_id: int, ids: list[int]) -> None:
        # Every genre of ids goes into the one of into_id in one transaction: their songs, their external ids and their
        # names as aliases. Then they are deleted
        into, removed = await self.lock_merge_rows(into_id, ids)
        removed_ids = [genre.id for genre in removed]
        song_ids = await self.repository.move_children(GenreSong, "genre_id", removed_ids, into_id, "song_id")
        await self.repository.move_children(GenreExternalId, "genre_id", removed_ids, into_id, EXTERNAL_ID_KEY)
        await self.repository.move_not_duplicates(removed_ids, into_id)
        self.merge_aliases(into, removed)
        await self.repository.delete_models_by_ids(removed_ids)
        await self.session.commit()
        self.announce_changes([into_id], removed_ids)
        if song_ids:
            get_ws_hub().publish_change("songs", sorted(set(song_ids)), [])

    def build_unique_key(self, item: dict[str, Any]) -> Hashable | None:
        # One genre per folded name
        return fold_for_search(self.read_new_name(item))

    async def find_ids_by_unique_keys(self, keys: list[Hashable]) -> dict[Hashable, int]:
        genres = await self.repository.find_genres_by_searchable_names(keys)
        id_by_key = {}
        for genre in genres:
            id_by_key[genre.name_searchable] = genre.id
        return id_by_key

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        external_ids_by_owner = self.collect_children(models, relations, "external_ids")
        await self.replace_children(external_ids_by_owner, GenreExternalId, "genre_id")
