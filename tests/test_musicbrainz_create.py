import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock
from unittest.mock import AsyncMock

# The database lives in a temporary folder. Set before ov_radio reads its settings.
_TEMP = tempfile.TemporaryDirectory()
DATABASE_URL = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db"
os.environ["DATABASE_URL"] = DATABASE_URL
os.environ["STORAGE_DIR"] = _TEMP.name
os.environ["SECRET_KEY"] = "test"

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from sqlmodel import SQLModel  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.clients.musicbrainz import MusicBrainzClient  # noqa: E402
from ov_radio.controllers.resources import present_event  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.entities.filters import AlbumFilters, ArtistFilters  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.exceptions import FieldErrors  # noqa: E402
from ov_radio.models import Album, Artist, Song, SongStatus  # noqa: E402
from ov_radio.repositories import AlbumRepository, ArtistRepository  # noqa: E402
from ov_radio.services.album_service import AlbumService  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402
from ov_radio.storage import get_storage  # noqa: E402
from ov_radio.subsonic.subsonic_library import SubsonicLibrary  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent

# MusicBrainz ids made up for the tests: no network is used, the reads are stubbed
RELEASE_A = "11111111-1111-4111-8111-111111111111"
RELEASE_B = "22222222-2222-4222-8222-222222222222"
GROUP = "33333333-3333-4333-8333-333333333333"
EDITION_OLD = "44444444-4444-4444-8444-444444444441"
EDITION_NEW = "44444444-4444-4444-8444-444444444442"
EDITION_UNDATED = "44444444-4444-4444-8444-444444444443"
BAND = "55555555-5555-4555-8555-555555555555"
OTHER_BAND = "66666666-6666-4666-8666-666666666666"


class PlaceWorker:
    # Stands for the placing worker: keeps the song ids it was pushed
    def __init__(self) -> None:
        self.pushed: list[int] = []

    def push(self, song_id: int) -> None:
        self.pushed.append(song_id)


class ListingWithoutSongsTest(unittest.IsolatedAsyncioTestCase):
    # An album or an artist with no song is listed by the web, and the Subsonic API still hides it

    @classmethod
    def setUpClass(cls) -> None:
        os.environ["DATABASE_URL"] = DATABASE_URL
        os.environ["STORAGE_DIR"] = _TEMP.name
        get_settings.cache_clear()
        get_storage.cache_clear()
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "migrations"))
        command.upgrade(config, "head")

    async def asyncSetUp(self) -> None:
        self.engine = create_database_engine(DATABASE_URL)
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            for table in reversed(SQLModel.metadata.sorted_tables):
                await connection.execute(table.delete())
        bare = Artist(name="Bare")
        full = Artist(name="Full")
        empty = Album(name="Empty", artist=bare)
        filled = Album(name="Filled", artist=full)
        song = Song(title="One", status=SongStatus.READY, album=filled)
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            session.add_all([bare, full, empty, filled, song])
            await session.commit()
        self.bare_id: int = bare.id
        self.empty_id: int = empty.id

    async def test_web_lists_album_and_artist_without_songs(self) -> None:
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            albums = await AlbumRepository(session).search_with_counts(AlbumFilters(), 0, 100)
            self.assertEqual(sorted(album.name for album, _ in albums), ["Empty", "Filled"])
            self.assertEqual(await AlbumRepository(session).count(AlbumFilters()), 2)
            artists = await ArtistRepository(session).search_with_counts(ArtistFilters(), 0, 100)
            self.assertEqual(sorted(artist.name for artist, _, _ in artists), ["Bare", "Full"])
            self.assertEqual(await ArtistRepository(session).count(ArtistFilters()), 2)

    async def test_resources_give_album_without_songs(self) -> None:
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            groups = await AlbumService(session, EventHub(present_event), PlaceWorker()).find_groups([self.empty_id])
            self.assertEqual(len(groups), 1)
            self.assertEqual(groups[0].item.id, self.empty_id)

    async def test_subsonic_still_hides_album_and_artist_without_songs(self) -> None:
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            library = SubsonicLibrary(session)
            albums = await library.albums(AlbumFilters(), 0, None)
            self.assertEqual([album.name for album, _, _ in albums], ["Filled"])
            artists = await library.artists(None, 0, None)
            self.assertEqual([artist.name for artist, _ in artists], ["Full"])
            self.assertIsNone(await library.artist(self.bare_id))
            self.assertIsNone(await library.album(self.empty_id))


class CreateFromMusicBrainzTest(unittest.IsolatedAsyncioTestCase):
    # create_from_musicbrainz with MusicBrainz stubbed: the releases and release-groups are given in memory

    @classmethod
    def setUpClass(cls) -> None:
        os.environ["DATABASE_URL"] = DATABASE_URL
        os.environ["STORAGE_DIR"] = _TEMP.name
        get_settings.cache_clear()
        get_storage.cache_clear()
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "migrations"))
        command.upgrade(config, "head")

    async def asyncSetUp(self) -> None:
        self.engine = create_database_engine(DATABASE_URL)
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            for table in reversed(SQLModel.metadata.sorted_tables):
                await connection.execute(table.delete())
        self.releases: dict[str, dict] = {}
        self.groups: dict[str, list[dict]] = {}
        read_release = mock.patch.object(MusicBrainzClient, "release", AsyncMock(side_effect=self.read_release))
        read_group = mock.patch.object(
            MusicBrainzClient, "releases_of_group", AsyncMock(side_effect=self.read_group))
        for patch in (read_release, read_group):
            patch.start()
            self.addCleanup(patch.stop)

    def read_release(self, release_id: str) -> dict:
        # What MusicBrainz gives for a release id; {} for anything else
        return self.releases.get(release_id, {})

    def read_group(self, group_id: str) -> list[dict]:
        # The releases of a release-group; [] for anything else
        return self.groups.get(group_id, [])

    def give_release(
        self,
        release_id: str,
        title: str,
        date: str,
        group: str | None = None,
        status: str = "Official",
        artist_id: str = BAND,
        artist_name: str = "Band",
    ) -> dict:
        # A release as MusicBrainz gives it, with its artist credit and its release-group; in a group it is listed too
        release: dict = {
            "id": release_id,
            "title": title,
            "date": date,
            "status": status,
            "artist-credit": [{"artist": {"id": artist_id, "name": artist_name}}],
            "release-group": {"id": GROUP, "first-release-date": date},
        }
        self.releases[release_id] = release
        if group is not None:
            self.groups.setdefault(group, []).append(release)
        return release

    async def store(self, items: list) -> list:
        # Saves the given rows and gives them back with their ids
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            session.add_all(items)
            await session.commit()
        return items

    async def create(self, reference: str) -> tuple[Album, bool]:
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            service = AlbumService(session, EventHub(present_event), PlaceWorker())
            result: tuple[Album, bool] = await service.create_from_musicbrainz(reference)
            await session.commit()
            return result

    async def album_count(self) -> int:
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            return await AlbumRepository(session).count(AlbumFilters())

    async def test_new_album_is_saved_and_listed(self) -> None:
        self.give_release(RELEASE_A, "New Album", "2001-05-04")
        album, created = await self.create(RELEASE_A)
        self.assertTrue(created)
        self.assertEqual(album.musicbrainz_id, RELEASE_A)
        self.assertEqual(album.year, 2001)
        async with AsyncSession(self.engine, expire_on_commit=False) as session:
            groups = await AlbumService(session, EventHub(present_event), PlaceWorker()).find_groups([album.id])
            self.assertEqual([group.item.id for group in groups], [album.id])

    async def test_same_name_by_the_same_artist_with_other_id_is_taken(self) -> None:
        band = Artist(name="Band", musicbrainz_id=BAND)
        await self.store([band, Album(name="Taken", artist=band, musicbrainz_id=RELEASE_A)])
        self.give_release(RELEASE_B, "Taken", "2002")
        count: int = await self.album_count()
        with self.assertRaises(FieldErrors) as context:
            await self.create(RELEASE_B)
        self.assertEqual(context.exception.errors, {"reference": "taken"})
        self.assertEqual(await self.album_count(), count)

    async def test_same_name_under_another_artist_creates_a_new_album(self) -> None:
        other = Artist(name="Other", musicbrainz_id=OTHER_BAND)
        await self.store([Album(name="Shared", artist=other, musicbrainz_id=RELEASE_A)])
        self.give_release(RELEASE_B, "Shared", "2002")
        album, created = await self.create(RELEASE_B)
        self.assertTrue(created)
        self.assertEqual(album.musicbrainz_id, RELEASE_B)
        self.assertEqual(await self.album_count(), 2)

    async def test_album_of_the_artist_without_id_gets_the_id(self) -> None:
        band = Artist(name="Band", musicbrainz_id=BAND)
        plain, = await self.store([Album(name="Plain", artist=band)])
        self.give_release(RELEASE_A, "Plain", "1990")
        album, created = await self.create(RELEASE_A)
        self.assertFalse(created)
        self.assertEqual(album.id, plain.id)
        self.assertEqual(album.musicbrainz_id, RELEASE_A)

    async def test_release_group_becomes_its_earliest_official_release(self) -> None:
        self.give_release(EDITION_OLD, "Bootleg", "1980", group=GROUP, status="Bootleg")
        self.give_release(EDITION_NEW, "Later", "2003-02", group=GROUP)
        self.give_release(EDITION_UNDATED, "Undated", "", group=GROUP)
        self.give_release(RELEASE_A, "Earliest", "1999-07", group=GROUP)
        album, created = await self.create(GROUP)
        self.assertTrue(created)
        self.assertEqual(album.musicbrainz_id, RELEASE_A)
        self.assertEqual(album.name, "Earliest")
        self.assertEqual(album.year, 1999)

    async def test_release_group_with_an_edition_in_the_library_gives_that_album(self) -> None:
        band = Artist(name="Band", musicbrainz_id=BAND)
        edition, = await self.store([Album(name="Later", artist=band, musicbrainz_id=EDITION_NEW)])
        self.give_release(EDITION_OLD, "Earliest", "1999", group=GROUP)
        self.give_release(EDITION_NEW, "Later", "2003", group=GROUP)
        album, created = await self.create("https://musicbrainz.org/release-group/" + GROUP)
        self.assertFalse(created)
        self.assertEqual(album.id, edition.id)
        self.assertEqual(await self.album_count(), 1)


if __name__ == "__main__":
    unittest.main()
