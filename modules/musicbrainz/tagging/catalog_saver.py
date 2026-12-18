from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.base import Entity
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.genre_service import GenreService

from ..matching.recording_info import RecordingInfo

MUSICBRAINZ_PROVIDER = "musicbrainz.org"
ARTIST_KIND = "artist"
RELEASE_GROUP_KIND = "release-group"

MAX_GENRES = 3
MAX_GENRE_LENGTH = 100


class CatalogSaver:
    # Saves the artists, albums and genres of the recordings before the songs are locked; each save commits
    def __init__(self, session: AsyncSession, module_name: str) -> None:
        self.session = session
        self.module_name = module_name
        self.artist_service = ArtistService(session)
        self.album_service = AlbumService(session)
        self.genre_service = GenreService(session)

    async def save_artists(self, infos: list[RecordingInfo]) -> dict[str, int]:
        artists_by_id = self.collect_artists(infos)
        musicbrainz_ids = list(artists_by_id.keys())
        items = []
        for musicbrainz_id in musicbrainz_ids:
            items.append({
                "name": artists_by_id[musicbrainz_id]["name"],
                "external_ids": [self.build_external_id(ARTIST_KIND, musicbrainz_id)],
            })
        models = await self.artist_service.save(items)

        artist_ids = {}
        wanted_by_row = {}
        for position, musicbrainz_id in enumerate(musicbrainz_ids):
            row_id = models[position].id
            artist_ids[musicbrainz_id] = row_id
            if row_id not in wanted_by_row:
                wanted_by_row[row_id] = {"kind": ARTIST_KIND, "musicbrainz_id": musicbrainz_id}
        await self.add_missing_musicbrainz_ids(self.artist_service, wanted_by_row)
        return artist_ids

    async def save_albums(self, infos: list[RecordingInfo], artist_ids: dict[str, int]) -> dict[str, int]:
        albums_by_id = self.collect_albums(infos)
        musicbrainz_ids = list(albums_by_id.keys())
        items = []
        for musicbrainz_id in musicbrainz_ids:
            album = albums_by_id[musicbrainz_id]
            items.append({
                "name": album["name"],
                "artist_ids": self.build_album_artist_ids(album, artist_ids),
                "year": album["year"],
                "external_ids": [self.build_external_id(RELEASE_GROUP_KIND, musicbrainz_id)],
            })
        models = await self.album_service.save(items)

        album_ids = {}
        wanted_by_row = {}
        for position, musicbrainz_id in enumerate(musicbrainz_ids):
            row_id = models[position].id
            album_ids[musicbrainz_id] = row_id
            if row_id not in wanted_by_row:
                wanted_by_row[row_id] = {
                    "kind": RELEASE_GROUP_KIND,
                    "musicbrainz_id": musicbrainz_id,
                    "year": albums_by_id[musicbrainz_id]["year"],
                }
        await self.add_missing_musicbrainz_ids(self.album_service, wanted_by_row)
        return album_ids

    async def save_genres(self, infos: list[RecordingInfo]) -> dict[str, list[int]]:
        names_by_recording_id = {}
        names: list[str] = []
        for info in infos:
            recording_names = self.clean_names(info.genres)
            names_by_recording_id[info.recording_id] = recording_names
            for name in recording_names:
                if name not in names:
                    names.append(name)

        models = await self.genre_service.save([{"name": name} for name in names])
        genre_id_by_name = {}
        for position, name in enumerate(names):
            genre_id_by_name[name] = models[position].id

        genre_ids_by_recording_id = {}
        for recording_id, recording_names in names_by_recording_id.items():
            genre_ids = []
            for name in recording_names:
                genre_id = genre_id_by_name[name]
                if genre_id not in genre_ids:
                    genre_ids.append(genre_id)
            genre_ids_by_recording_id[recording_id] = genre_ids
        return genre_ids_by_recording_id

    def collect_artists(self, infos: list[RecordingInfo]) -> dict[str, dict[str, str]]:
        # The artists of the recordings and the album artists by MusicBrainz id; the first name kept
        artists_by_id = {}
        for info in infos:
            candidates = list(info.artists)
            if info.album is not None:
                candidates.extend(info.album["artists"])
            for candidate in candidates:
                if candidate["musicbrainz_id"] not in artists_by_id:
                    artists_by_id[candidate["musicbrainz_id"]] = candidate
        return artists_by_id

    def build_album_artist_ids(self, album: dict[str, Any], artist_ids: dict[str, int]) -> list[int]:
        # The rows of the album artists in their order; various artists have none
        row_ids: list[int] = []
        for artist in album["artists"]:
            row_id = artist_ids[artist["musicbrainz_id"]]
            if row_id not in row_ids:
                row_ids.append(row_id)
        return row_ids

    def collect_albums(self, infos: list[RecordingInfo]) -> dict[str, dict[str, Any]]:
        albums_by_id = {}
        for info in infos:
            if info.album is None:
                continue
            if info.album["musicbrainz_id"] not in albums_by_id:
                albums_by_id[info.album["musicbrainz_id"]] = info.album
        return albums_by_id

    def clean_names(self, genres: list[str]) -> list[str]:
        cleaned: list[str] = []
        for genre in genres[:MAX_GENRES]:
            name = (genre[:1].upper() + genre[1:])[:MAX_GENRE_LENGTH]
            cleaned.append(name)
        return cleaned

    def build_external_id(self, kind: str, musicbrainz_id: str) -> dict[str, Any]:
        musicbrainz = get_module_registry().find_external_key(MUSICBRAINZ_PROVIDER)
        return {
            "provider": MUSICBRAINZ_PROVIDER,
            "external_id": musicbrainz.build_external_id({"kind": kind, "id": musicbrainz_id}),
            "source": self.module_name,
            "extras": {},
        }

    async def add_missing_musicbrainz_ids(
        self,
        service: BasicCrudService,
        wanted_by_row: dict[int, dict[str, Any]],
    ) -> None:
        # An existing row without a MusicBrainz id gets it, and an album without year gets the year; a row of another
        # MusicBrainz id is somebody else's and stays as it is
        rows = await service.find_locked_by_ids(list(wanted_by_row.keys()))
        items = []
        for row in rows:
            item = self.build_missing_item(row, wanted_by_row[row.id])
            if item is not None:
                items.append(item)
        if items:
            await service.save(items)
            return
        await self.session.commit()

    def build_missing_item(self, row: Entity, wanted: dict[str, Any]) -> dict[str, Any] | None:
        existing_musicbrainz_id = self.find_musicbrainz_id(row)
        if existing_musicbrainz_id is not None and existing_musicbrainz_id != wanted["musicbrainz_id"]:
            return None

        item: dict[str, Any] = {"id": row.id}
        if existing_musicbrainz_id is None:
            external_ids = []
            for existing in row.external_ids:
                external_ids.append({
                    "provider": existing.provider,
                    "external_id": existing.external_id,
                    "source": existing.source,
                    "extras": existing.extras,
                })
            external_ids.append(self.build_external_id(wanted["kind"], wanted["musicbrainz_id"]))
            item["external_ids"] = external_ids
        if "year" in wanted and row.year is None and wanted["year"] is not None:
            item["year"] = wanted["year"]
        if "external_ids" not in item and "year" not in item:
            return None
        return item

    def find_musicbrainz_id(self, row: Entity) -> str | None:
        # The MusicBrainz id itself, read back from the stored id of the row
        musicbrainz = get_module_registry().find_external_key(MUSICBRAINZ_PROVIDER)
        for existing in row.external_ids:
            if existing.provider == MUSICBRAINZ_PROVIDER:
                return musicbrainz.split_external_id(existing.external_id)["id"]
        return None
