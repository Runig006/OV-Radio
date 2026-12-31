from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

from collections.abc import AsyncIterator
from typing import Any

from ov_radio.database.sessions import session_factory
from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.song_service import SongService

# Rows of the catalog for the tests, saved through the services as the app saves them
SAMPLE_DURATION = 200
SAMPLE_SOURCE = "test"


async def iterate_no_songs() -> AsyncIterator[tuple[Song, bool]]:
    # What a download module answers for a source of its own that has nothing new
    for song in []:
        yield song, False


def make_source_form(source_type: str) -> dict[str, Any]:
    # A form of a fake download module, for Module.list_resources_forms
    field = {
        "key": "key",
        "type": "string",
        "default": None,
        "required": True,
    }
    return {
        "type": source_type,
        "fields": [field],
    }


def make_external_id(provider: str, key_type: str, external_id: str) -> dict[str, Any]:
    return {
        "provider": provider,
        "key_type": key_type,
        "external_id": external_id,
        "source": SAMPLE_SOURCE,
    }


def build_ids_filter(song_ids: list[int]) -> dict[str, Any]:
    # The list filter of the songs with those ids, as the add to a radio takes it
    return {
        "filters": {
            "ids": song_ids,
        },
    }


def build_added_answer(added: int, total: int) -> dict[str, int]:
    # What the add of songs to a radio answers
    return {
        "added": added,
        "total": total,
    }


async def create_artist(name: str) -> int:
    async with session_factory() as session:
        artists = await ArtistService(session).save([{"name": name}])
    return artists[0].id


async def create_album(name: str, artist_id: int, external_ids: list[dict[str, Any]]) -> int:
    item = {
        "name": name,
        "artist_ids": [artist_id],
        "external_ids": external_ids,
    }
    async with session_factory() as session:
        albums = await AlbumService(session).save([item])
    return albums[0].id


async def create_song(title: str, artist_id: int | None = None, album_id: int | None = None,
                      info_hint: dict[str, Any] | None = None, external_ids: list[dict[str, Any]] | None = None) -> int:
    # A placed song waiting for meta, with its primary artist and album when they are given
    item = {
        "title": title,
        "origin": SongOrigin.UPLOAD,
        "file_status": FileStatus.PLACED,
        "info_status": InfoStatus.PENDING,
        "duration": SAMPLE_DURATION,
    }
    if artist_id is not None:
        artist_entry = {
            "artist_id": artist_id,
            "is_primary": True,
        }
        item["artists"] = [artist_entry]
    if album_id is not None:
        album_entry = {
            "album_id": album_id,
            "disc": 1,
            "track": 1,
            "is_primary": True,
        }
        item["albums"] = [album_entry]
    if info_hint is not None:
        item["info_hint"] = info_hint
    if external_ids is not None:
        item["external_ids"] = external_ids
    async with session_factory() as session:
        songs = await SongService(session).save([item])
    return songs[0].id


async def save_song_values(song_id: int, values: dict[str, Any]) -> None:
    item = {
        "id": song_id,
    }
    item.update(values)
    async with session_factory() as session:
        await SongService(session).save([item])


async def find_song(song_id: int) -> Song:
    async with session_factory() as session:
        return await session.get(Song, song_id)
