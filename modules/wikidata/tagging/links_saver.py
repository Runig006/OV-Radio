from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import Entity
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.genre_service import GenreService
from ov_radio.services.crud.song_service import SongService

from ..clients.wikidata_entry import WikidataEntry

# Providers a row takes from one source only: a second one would be a repeat, not a missing link
ONE_PER_ROW_PROVIDERS = ("wikidata.org", "spotify.com", "official_website")

MAX_GENRES = 3
MAX_GENRE_LENGTH = 100


class LinksSaver:
    # Saves the links and genres of the Wikidata entries; every save ends with a commit, even when it changes nothing
    def __init__(self, session: AsyncSession, module_name: str) -> None:
        self.session = session
        self.module_name = module_name
        self.song_service = SongService(session)
        self.genre_service = GenreService(session)

    async def save_links(self, service: BasicCrudService, entry_by_row_id: dict[int, WikidataEntry]) -> None:
        if not entry_by_row_id:
            await self.session.commit()
            return
        rows = await service.find_locked_by_ids(list(entry_by_row_id.keys()))
        items = []
        for row in rows:
            missing = self.find_missing_external_ids(row, entry_by_row_id[row.id])
            if missing:
                items.append({
                    "id": row.id,
                    "external_ids": self.build_existing_external_ids(row) + missing,
                })
        if items:
            await service.save(items)
            return
        await self.session.commit()

    async def save_genres(self, genre_names_by_song_id: dict[int, list[str]]) -> None:
        cleaned_by_song_id = {}
        names: list[str] = []
        for song_id, song_names in genre_names_by_song_id.items():
            cleaned = self.clean_names(song_names)
            cleaned_by_song_id[song_id] = cleaned
            for name in cleaned:
                if name not in names:
                    names.append(name)
        if not names:
            await self.session.commit()
            return

        genres = await self.genre_service.save([{"name": name} for name in names])
        genre_id_by_name = {}
        for position, name in enumerate(names):
            genre_id_by_name[name] = genres[position].id

        songs = await self.song_service.find_locked_by_ids(list(cleaned_by_song_id.keys()))
        items = []
        for song in songs:
            if song.deleted_at is not None or song.block_meta or len(song.genre_songs) > 0:
                continue
            genre_ids = self.build_genre_ids(cleaned_by_song_id[song.id], genre_id_by_name)
            if genre_ids:
                item = {
                    "id": song.id,
                    "genre_ids": genre_ids,
                }
                items.append(item)
        if items:
            await self.song_service.save(items)
            return
        await self.session.commit()

    def clean_names(self, names: list[str]) -> list[str]:
        cleaned: list[str] = []
        for name in names:
            text = (name[:1].upper() + name[1:])[:MAX_GENRE_LENGTH]
            if text not in cleaned:
                cleaned.append(text)
        return cleaned[:MAX_GENRES]

    def build_genre_ids(self, names: list[str], genre_id_by_name: dict[str, int]) -> list[int]:
        genre_ids: list[int] = []
        for name in names:
            genre_id = genre_id_by_name[name]
            if genre_id not in genre_ids:
                genre_ids.append(genre_id)
        return genre_ids

    def build_existing_external_ids(self, row: Entity) -> list[dict[str, Any]]:
        external_ids = []
        for existing in row.external_ids:
            external_ids.append({
                "provider": existing.provider,
                "key_type": existing.key_type,
                "external_id": existing.external_id,
                "source": existing.source,
            })
        return external_ids

    def find_missing_external_ids(self, row: Entity, entry: WikidataEntry) -> list[dict[str, Any]]:
        missing = []
        for wanted in entry.external_ids:
            provider = wanted["provider"]
            if provider in ONE_PER_ROW_PROVIDERS and self.row_has_provider(row, provider):
                continue
            if self.row_has_triple(row, provider, wanted["key_type"], wanted["external_id"]):
                continue
            missing.append({
                "provider": provider,
                "key_type": wanted["key_type"],
                "external_id": wanted["external_id"],
                "source": self.module_name,
            })
        return missing

    def row_has_provider(self, row: Entity, provider: str) -> bool:
        for existing in row.external_ids:
            if existing.provider == provider:
                return True
        return False

    def row_has_triple(self, row: Entity, provider: str, key_type: str, external_id: str) -> bool:
        for existing in row.external_ids:
            if existing.provider == provider and existing.key_type == key_type and existing.external_id == external_id:
                return True
        return False
