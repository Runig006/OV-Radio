import hashlib
import os
import tempfile
import unittest
import uuid
from datetime import UTC, datetime, timedelta
from unittest import mock
from urllib.parse import unquote

# Everything lives in a temporary folder: database, storage and trash. Set before ov_radio reads its settings.
_TEMP = tempfile.TemporaryDirectory()
os.environ["DATABASE_URL"] = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db"
os.environ["STORAGE_DIR"] = _TEMP.name
os.environ["SECRET_KEY"] = "test"

import httpx  # noqa: E402
import ov_radio.modules.metadata.get_metadata_modules as metadata_lookup  # noqa: E402
from cashews import cache  # noqa: E402
from sqlalchemy import event  # noqa: E402
from sqlmodel import SQLModel, select  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.app_settings import get_app_settings  # noqa: E402
from ov_radio.clients import base, musicbrainz  # noqa: E402
from ov_radio.clients.base import SERVICE_INTERVALS, ServiceError, Throttle  # noqa: E402
from ov_radio.controllers.api import album_controller, artist_controller  # noqa: E402
from ov_radio.controllers.requests import AlbumListRequest, ArtistListRequest  # noqa: E402
from ov_radio.controllers.resources import present_event  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.enrichment import AlbumEnrichment, ArtistEnrichment  # noqa: E402
from ov_radio.enrichment.external_links import build_url, from_relations  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.models import Album, Artist, ArtistExternalId, Enrichment, Song, SongStatus  # noqa: E402
from ov_radio.modules import ModuleKind, Modules  # noqa: E402
from ov_radio.repositories import ArtistRepository, EnrichmentRepository  # noqa: E402
from ov_radio.services.album_service import AlbumService  # noqa: E402
from ov_radio.services.artist_service import ArtistService  # noqa: E402
from ov_radio.storage import get_storage  # noqa: E402

NOW = datetime(2026, 12, 13, 10, 0, 0, tzinfo=UTC)


def instant_throttles() -> dict[str, Throttle]:
    # A throttle that never waits for each service
    throttles: dict[str, Throttle] = {}
    for service in SERVICE_INTERVALS:
        throttles[service] = Throttle(0)
    return throttles


class SwitchesFake:
    # Stands for the AppSettings that start_modules reads: the switches only
    def __init__(self, values: dict[str, bool]) -> None:
        self.values: dict[str, bool] = values

    def get(self, key: str) -> bool:
        return self.values[key]


class FakeWeb:
    # What the mocked services answer; every other request is a 500, so a real call shows up as a failure
    def __init__(self) -> None:
        self.qids: dict[str, str] = {}
        # More MusicBrainz links of an entity, by its id, after its Wikidata one
        self.relations: dict[str, list[dict]] = {}
        self.entities: dict[str, dict] = {}
        self.summaries: dict[str, str] = {}
        self.picture: bytes = b"\xff\xd8first"
        # Every Wikipedia request, to see what the cache saves
        self.wikipedia_requests: list[str] = []
        # The hosts that answer with an error
        self.failing: set[str] = set()
        self.wikidata_requests: int = 0

    def handle(self, request: httpx.Request) -> httpx.Response:
        host: str = request.url.host
        if host in self.failing:
            return httpx.Response(500, text="down")
        if host == "musicbrainz.org":
            mbid: str = request.url.path.rsplit("/", 1)[-1]
            qid: str | None = self.qids.get(mbid)
            if qid is None:
                return httpx.Response(404)
            relation: dict = {"type": "wikidata", "url": {"resource": "https://www.wikidata.org/wiki/" + qid}}
            return httpx.Response(200, json={"relations": [relation] + self.relations.get(mbid, [])})
        if host == "www.wikidata.org":
            self.wikidata_requests += 1
            qid = request.url.params["ids"]
            entity: dict = {"missing": ""}
            if qid in self.entities:
                entity = {**self.entities[qid], "id": qid}
            return httpx.Response(200, json={"entities": {qid: entity}})
        if host.endswith("wikipedia.org"):
            self.wikipedia_requests.append(str(request.url))
            title: str = unquote(request.url.path.rsplit("/", 1)[-1]).replace("_", " ")
            text: str | None = self.summaries.get(title)
            if text is None:
                return httpx.Response(404)
            page: str = "https://{}/wiki/{}".format(host, title)
            return httpx.Response(200, json={"extract": text, "content_urls": {"desktop": {"page": page}}})
        if host == "commons.wikimedia.org":
            return httpx.Response(200, content=self.picture, headers={"content-type": "image/jpeg"})
        if host == "api.deezer.com":
            return httpx.Response(200, json={"data": []})
        return httpx.Response(500, text="unexpected request to " + str(request.url))


class EnrichmentTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        self.engine = create_database_engine(os.environ["DATABASE_URL"])
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            await connection.run_sync(SQLModel.metadata.drop_all)
            await connection.run_sync(SQLModel.metadata.create_all)
        self.web = FakeWeb()
        throttle = mock.patch.dict(base.SERVICE_THROTTLES, instant_throttles())
        throttle.start()
        self.addCleanup(throttle.stop)
        await get_app_settings().replace({"system.language": "es"})
        self.addAsyncCleanup(get_app_settings().replace, {"system.language": "es"})
        cache.setup("mem://")
        await cache.clear()
        await self.start_modules()

    async def start_modules(self) -> None:
        # The real metadata modules, started, with their HTTP cut over to the fake web
        transport = httpx.MockTransport(self.web.handle)
        switches: dict[str, bool] = {}
        for loaded in Modules().get_loaded_modules():
            switches["modules.{}.enabled".format(loaded.name)] = loaded.kind == ModuleKind.METADATA
        self.modules = Modules()
        await self.modules.start_modules(SwitchesFake(switches))
        self.addAsyncCleanup(self.modules.stop_modules)
        for module in self.modules.get_modules_of_kind(ModuleKind.METADATA):
            await module.client.http.aclose()
            if module.NAME == "musicbrainz":
                module.client.http = httpx.AsyncClient(base_url=musicbrainz.URL, transport=transport)
            else:
                module.client.http = httpx.AsyncClient(transport=transport)
        patcher = mock.patch.object(metadata_lookup, "get_modules", return_value=self.modules)
        patcher.start()
        self.addCleanup(patcher.stop)

    def session(self) -> AsyncSession:
        return AsyncSession(self.engine, expire_on_commit=False)

    @staticmethod
    def link(session: AsyncSession, artist: Artist, provider: str, external_id: str, extras: dict | None = None) -> None:
        session.add(ArtistExternalId(artist_id=artist.id, provider=provider, external_id=external_id,
                                     extras=extras or {}))

    async def add_artist(self, session: AsyncSession, name: str, with_mbid: bool = True) -> Artist:
        artist = Artist(name=name, musicbrainz_id=str(uuid.uuid4()) if with_mbid else None)
        session.add(artist)
        await session.flush()
        return artist

    async def add_album(self, session: AsyncSession, artist: Artist, name: str, status: SongStatus | None) -> Album:
        album = Album(name=name, artist_id=artist.id)
        session.add(album)
        await session.flush()
        if status is not None:
            session.add(Song(title=name + " song", status=status, album_id=album.id))
            await session.flush()
        return album

    async def queries(self, page) -> int:
        # How many SQL statements one call runs
        statements: list[str] = []

        def record(connection, cursor, statement, parameters, context, executemany) -> None:
            statements.append(statement)

        event.listen(self.engine.sync_engine, "before_cursor_execute", record)
        try:
            await page()
        finally:
            event.remove(self.engine.sync_engine, "before_cursor_execute", record)
        return len(statements)

    async def artists_page(self, limit: int):
        async with self.session() as session:
            return await artist_controller.index(
                ArtistListRequest(limit=limit), ArtistService(session, EventHub(present_event), None),
            )

    async def albums_page(self, limit: int):
        async with self.session() as session:
            return await album_controller.index(
                AlbumListRequest(limit=limit), AlbumService(session, EventHub(present_event), None),
            )

    async def test_album_image_is_its_cover(self) -> None:
        # The name the album row keeps, as a public URL under media; no song is read for it
        name: str = "0123456789abcdef0123456789abcdef01234567.jpg"
        async with self.session() as session:
            artist = await self.add_artist(session, "Band")
            covered = Album(name="Covered", artist_id=artist.id, cover=name)
            bare = Album(name="Bare", artist_id=artist.id)
            session.add_all([covered, bare])
            await session.flush()
            session.add(Song(title="one", status=SongStatus.READY, album_id=covered.id))
            session.add(Song(title="two", status=SongStatus.READY, album_id=bare.id, cover=name))
            await session.commit()
        page = await self.albums_page(50)
        self.assertEqual({item.name: item.image for item in page.data},
                         {"Covered": "/media/covers/albums/" + name, "Bare": None})

    async def test_due_ids_only_due_and_limited(self) -> None:
        now: datetime = NOW
        async with self.session() as session:
            due: list[int] = []
            never = await self.add_artist(session, "never")
            due.append(never.id)
            fresh = await self.add_artist(session, "fresh")
            session.add(Enrichment(entity_type="artist", entity_id=fresh.id, checked_at=now, languages_checked=",es,"))
            self.link(session, fresh, "wikidata", "Q1")
            self.link(session, fresh, "wikipedia", "https://es.wikipedia.org/wiki/T", {"language": "es"})
            broke_old = await self.add_artist(session, "broke old")
            session.add(Enrichment(entity_type="artist", entity_id=broke_old.id, checked_at=now - timedelta(days=8),
                                   last_error="boom"))
            due.append(broke_old.id)
            broke_new = await self.add_artist(session, "broke new")
            session.add(Enrichment(entity_type="artist", entity_id=broke_new.id, checked_at=now - timedelta(days=1),
                                   last_error="boom"))
            untried = await self.add_artist(session, "untried")
            session.add(Enrichment(entity_type="artist", entity_id=untried.id, checked_at=now - timedelta(days=1)))
            self.link(session, untried, "wikidata", "Q2")
            due.append(untried.id)
            tried_recent = await self.add_artist(session, "tried recent")
            session.add(Enrichment(entity_type="artist", entity_id=tried_recent.id,
                                   checked_at=now - timedelta(days=1), languages_checked=",es,"))
            self.link(session, tried_recent, "wikidata", "Q3")
            tried_old = await self.add_artist(session, "tried old")
            session.add(Enrichment(entity_type="artist", entity_id=tried_old.id,
                                   checked_at=now - timedelta(days=31), languages_checked=",es,"))
            self.link(session, tried_old, "wikidata", "Q4")
            due.append(tried_old.id)
            await self.add_artist(session, "no mbid", with_mbid=False)
            no_wikidata = await self.add_artist(session, "no wikidata")
            session.add(Enrichment(entity_type="artist", entity_id=no_wikidata.id, checked_at=now - timedelta(days=60)))
            await session.commit()
            self.assertEqual(await ArtistRepository(session).due_ids("es", now, 50), sorted(due))
            for index in range(25):
                extra = await self.add_artist(session, "extra {:02d}".format(index))
                due.append(extra.id)
            await session.commit()
            page: list[int] = await ArtistRepository(session).due_ids("es", now, 20)
        self.assertEqual(page, sorted(due)[:20])
        self.assertEqual(len(page), 20)

    async def test_query_count_does_not_grow_with_the_page(self) -> None:
        async with self.session() as session:
            for index in range(50):
                artist = await self.add_artist(session, "Artist {:02d}".format(index))
                await self.add_album(session, artist, "Album {:02d}".format(index),
                                     SongStatus.READY if index % 2 == 0 else None)
            await session.commit()
        self.assertEqual(await self.queries(lambda: self.artists_page(2)),
                         await self.queries(lambda: self.artists_page(50)))
        self.assertEqual(await self.queries(lambda: self.albums_page(2)),
                         await self.queries(lambda: self.albums_page(50)))

    async def test_language_switch_makes_only_untried_languages_due(self) -> None:
        self.web.qids = {"mbid-a": "Q10", "mbid-d": "Q11"}
        self.web.entities = {
            "Q10": {"sitelinks": {"enwiki": {"title": "Band A"}}},
            "Q11": {"sitelinks": {}},
        }
        self.web.summaries = {"Band A": "Summary in English"}
        async with self.session() as session:
            band_a = Artist(name="Band A", musicbrainz_id="mbid-a")
            band_b = Artist(name="Band B", musicbrainz_id="mbid-b")
            band_d = Artist(name="Band D", musicbrainz_id="mbid-d")
            session.add_all([band_a, band_b, band_d])
            await session.flush()
            session.add(Enrichment(entity_type="artist", entity_id=band_a.id,
                                   checked_at=NOW - timedelta(days=1), languages_checked=",es,"))
            self.link(session, band_a, "wikidata", "Q10")
            self.link(session, band_a, "wikipedia", "https://es.wikipedia.org/wiki/Banda_A", {"language": "es"})
            session.add(Enrichment(entity_type="artist", entity_id=band_b.id,
                                   checked_at=NOW - timedelta(days=1), languages_checked=",en,"))
            self.link(session, band_b, "wikidata", "Q12")
            session.add(Enrichment(entity_type="artist", entity_id=band_d.id,
                                   checked_at=NOW - timedelta(days=1), languages_checked=",es,"))
            self.link(session, band_d, "wikidata", "Q11")
            await session.commit()
            ids_a: int = band_a.id
            ids_b: int = band_b.id
            ids_d: int = band_d.id
        await get_app_settings().replace({"system.language": "en"})
        async with self.session() as session:
            due: list[int] = await ArtistRepository(session).due_ids("en", NOW, 50)
            self.assertEqual(due, sorted([ids_a, ids_d]))
            self.assertNotIn(ids_b, due)
            artist = await ArtistRepository(session).find(ids_a)
            self.assertTrue(await ArtistEnrichment(session).enrich(artist))
            artist = await ArtistRepository(session).find(ids_d)
            self.assertTrue(await ArtistEnrichment(session).enrich(artist))
        async with self.session() as session:
            articles = await session.exec(select(ArtistExternalId).where(
                ArtistExternalId.artist_id == ids_a, ArtistExternalId.provider == "wikipedia",
            ))
            self.assertEqual(sorted(row.extras["language"] for row in articles.all()), ["en", "es"])
            enrichment = await session.exec(select(Enrichment).where(Enrichment.entity_id == ids_a))
            self.assertEqual(enrichment.one().languages_checked, ",es,en,")
            due = await ArtistRepository(session).due_ids("en", NOW, 50)
        self.assertNotIn(ids_a, due)
        self.assertNotIn(ids_d, due)
        self.assertNotIn(ids_b, due)

    async def test_artist_pictures_go_to_its_folder_and_the_first_is_the_main_one(self) -> None:
        self.web.qids = {"mbid-e": "Q20"}
        self.web.entities = {"Q20": {
            "sitelinks": {},
            "claims": {"P18": [{"mainsnak": {"datavalue": {"value": "Band.jpg"}}}]},
        }}
        async with self.session() as session:
            band = Artist(name="Band E", musicbrainz_id="mbid-e")
            session.add(band)
            await session.commit()
            band_id: int = band.id
        async with self.session() as session:
            self.assertIsNone(
                (await artist_controller.show(band_id, ArtistService(session, EventHub(present_event), None))).image,
            )
        async with self.session() as session:
            artist = await ArtistRepository(session).find(band_id)
            await ArtistEnrichment(session).enrich(artist)
        first: str = hashlib.sha1(b"\xff\xd8first").hexdigest() + ".jpg"
        folder = get_storage().artist_folder(band_id)
        async with self.session() as session:
            shown = await artist_controller.show(band_id, ArtistService(session, EventHub(present_event), None))
            self.assertEqual(shown.image, "/media/artists/{}/{}".format(band_id, first))
        self.assertTrue((folder / first).is_file())
        # A later look adds its new picture beside the first; the main one stays while its file is there
        self.web.picture = b"\xff\xd8second"
        async with self.session() as session:
            artist = await ArtistRepository(session).find(band_id)
            await ArtistEnrichment(session).enrich(artist)
        second: str = hashlib.sha1(b"\xff\xd8second").hexdigest() + ".jpg"
        self.assertTrue((folder / second).is_file())
        async with self.session() as session:
            shown = await artist_controller.show(band_id, ArtistService(session, EventHub(present_event), None))
            self.assertEqual(shown.image, "/media/artists/{}/{}".format(band_id, first))
            page = await artist_controller.index(
                ArtistListRequest(), ArtistService(session, EventHub(present_event), None),
            )
        row = [item for item in page.data if item.id == band_id][0]
        self.assertEqual(row.model_dump(), shown.model_dump())

    async def test_ids_from_musicbrainz_and_wikidata_with_their_extras(self) -> None:
        self.web.qids = {"mbid-f": "Q30"}
        self.web.relations = {"mbid-f": [
            {"type": "free streaming", "url": {"resource": "https://open.spotify.com/artist/3qm84nBOXUEQ2vnTfUTTFC"}},
            {"type": "discogs", "url": {"resource": "https://www.discogs.com/artist/124535"}},
            {"type": "official homepage", "url": {"resource": "https://www.band-f.com/"}},
            {"type": "social network", "url": {"resource": "https://twitter.com/bandf"}},
        ]}
        self.web.entities = {"Q30": {
            "sitelinks": {"eswiki": {"title": "Banda F"}, "enwiki": {"title": "Band F"}},
            "claims": {
                "P1902": [{"mainsnak": {"datavalue": {"value": "3qm84nBOXUEQ2vnTfUTTFC"}}}],
                "P2722": [{"mainsnak": {"datavalue": {"value": "663"}}}],
            },
        }}
        async with self.session() as session:
            band = Artist(name="Band F", musicbrainz_id="mbid-f")
            session.add(band)
            await session.commit()
            band_id: int = band.id
        async with self.session() as session:
            artist = await ArtistRepository(session).find(band_id)
            self.assertTrue(await ArtistEnrichment(session).enrich(artist))
        async with self.session() as session:
            shown = await artist_controller.show(band_id, ArtistService(session, EventHub(present_event), None))
        found = [(item.provider, item.external_id, item.extras) for item in shown.external_ids]
        self.assertEqual(found, [
            ("wikidata", "Q30", {}),
            ("spotify", "3qm84nBOXUEQ2vnTfUTTFC", {}),
            ("discogs", "124535", {"type": "artist"}),
            ("website", "https://www.band-f.com/", {}),
            ("deezer", "663", {}),
            ("wikipedia", "https://es.wikipedia.org/wiki/Banda_F", {"language": "es"}),
            ("wikipedia", "https://en.wikipedia.org/wiki/Band_F", {"language": "en"}),
        ])

    async def test_a_deezer_failure_keeps_the_musicbrainz_and_wikidata_results(self) -> None:
        self.web.failing = {"api.deezer.com"}
        self.web.qids = {"mbid-h": "Q40"}
        self.web.entities = {"Q40": {"claims": {"P18": [{"mainsnak": {"datavalue": {"value": "Band H.jpg"}}}]}}}
        async with self.session() as session:
            band = Artist(name="Band H", musicbrainz_id="mbid-h")
            session.add(band)
            await session.commit()
            band_id: int = band.id
        async with self.session() as session:
            artist = await ArtistRepository(session).find(band_id)
            self.assertTrue(await ArtistEnrichment(session).enrich(artist))
        async with self.session() as session:
            shown = await artist_controller.show(band_id, ArtistService(session, EventHub(present_event), None))
        self.assertEqual([item.provider for item in shown.external_ids], ["wikidata"])
        self.assertIsNotNone(shown.image)

    async def test_a_musicbrainz_failure_is_skipped_and_the_others_are_kept(self) -> None:
        self.web.failing = {"musicbrainz.org"}
        async with self.session() as session:
            band = Artist(name="Band I", musicbrainz_id="mbid-i")
            session.add(band)
            await session.commit()
            band_id: int = band.id
        async with self.session() as session:
            artist = await ArtistRepository(session).find(band_id)
            self.assertTrue(await ArtistEnrichment(session).enrich(artist))

    async def test_the_artist_fails_when_every_module_fails(self) -> None:
        async with self.session() as session:
            band = Artist(name="Band J", musicbrainz_id="mbid-j")
            session.add(band)
            await session.commit()
            band_id: int = band.id
        broken = mock.AsyncMock(side_effect=ServiceError("down"))
        async with self.session() as session:
            artist = await ArtistRepository(session).find(band_id)
            for module in self.modules.get_modules_of_kind(ModuleKind.METADATA):
                for method in ("get_entity_ids", "get_artist_pictures"):
                    patcher = mock.patch.object(module, method, broken)
                    patcher.start()
                    self.addCleanup(patcher.stop)
            self.assertFalse(await ArtistEnrichment(session).enrich(artist))
        async with self.session() as session:
            enrichment = await EnrichmentRepository(session).find_for("artist", band_id)
        self.assertIn("musicbrainz: down", enrichment.last_error)
        self.assertIn("wikidata: down", enrichment.last_error)

    async def test_description_is_asked_once_and_then_cached(self) -> None:
        self.web.summaries = {"Banda G": "Texto de la banda"}
        async with self.session() as session:
            band = await self.add_artist(session, "Band G")
            self.link(session, band, "wikipedia", "https://en.wikipedia.org/wiki/Band_G", {"language": "en"})
            self.link(session, band, "wikipedia", "https://es.wikipedia.org/wiki/Banda_G", {"language": "es"})
            await session.commit()
            band_id: int = band.id
        for _ in range(2):
            async with self.session() as session:
                shown = await artist_controller.show_description(
                    band_id, ArtistService(session, EventHub(present_event), None),
                )
            self.assertEqual(shown.text, "Texto de la banda")
            self.assertEqual(shown.language, "es")
        self.assertEqual(len(self.web.wikipedia_requests), 1)

    def test_links_read_from_their_address(self) -> None:
        relations: list[dict] = []
        for url in [
            "https://www.discogs.com/master/45678",
            "https://www.amazon.co.uk/gp/product/B000002OTL",
            "https://www.youtube.com/channel/UCIak6JLVOjqhStxrL1Lcytw",
            "https://music.apple.com/us/artist/106621",
            "https://bandf.bandcamp.com/",
            "https://www.imdb.com/name/nm1655276/",
        ]:
            relations.append({"type": "x", "url": {"resource": url}})
        found = [(item.provider, item.external_id, item.extras) for item in from_relations(relations)]
        self.assertEqual(found, [
            ("discogs", "45678", {"type": "master"}),
            ("amazon", "B000002OTL", {"domain": "amazon.co.uk"}),
            ("youtube", "UCIak6JLVOjqhStxrL1Lcytw", {}),
            ("apple_music", "106621", {}),
            ("bandcamp", "bandf", {}),
        ])

    def test_the_backend_builds_the_same_links_the_front_built(self) -> None:
        # Every address the front built before the backend did, written out literally
        cases: list[tuple[str, str, dict, str, str]] = [
            ("wikipedia", "https://es.wikipedia.org/wiki/Banda_F", {}, "artist", "https://es.wikipedia.org/wiki/Banda_F"),
            ("website", "https://www.band-f.com/", {}, "artist", "https://www.band-f.com/"),
            ("spotify", "3qm84", {}, "artist", "https://open.spotify.com/artist/3qm84"),
            ("spotify", "3qm84", {}, "album", "https://open.spotify.com/album/3qm84"),
            ("spotify", "3qm84", {}, "song", "https://open.spotify.com/track/3qm84"),
            ("deezer", "663", {}, "artist", "https://www.deezer.com/artist/663"),
            ("deezer", "663", {}, "song", "https://www.deezer.com/track/663"),
            ("apple_music", "106621", {}, "album", "https://music.apple.com/album/106621"),
            ("apple_music", "106621", {}, "song", "https://music.apple.com/song/106621"),
            ("tidal", "77", {}, "artist", "https://tidal.com/browse/artist/77"),
            ("tidal", "77", {}, "song", "https://tidal.com/browse/track/77"),
            ("amazon_music", "B01", {}, "artist", "https://music.amazon.com/artists/B01"),
            ("amazon_music", "B01", {}, "album", "https://music.amazon.com/albums/B01"),
            ("amazon_music", "B01", {}, "song", "https://music.amazon.com/tracks/B01"),
            ("amazon", "B000002OTL", {}, "album", "https://www.amazon.com/dp/B000002OTL"),
            ("amazon", "B000002OTL", {"domain": "amazon.co.uk"}, "album", "https://www.amazon.co.uk/dp/B000002OTL"),
            ("youtube", "UCIak6JLVOjqhStxrL1Lcytw", {}, "artist", "https://www.youtube.com/channel/UCIak6JLVOjqhStxrL1Lcytw"),
            ("youtube", "@bandf", {}, "artist", "https://www.youtube.com/@bandf"),
            ("youtube", "dQw4w9WgXcQ", {}, "song", "https://www.youtube.com/watch?v=dQw4w9WgXcQ"),
            ("bandcamp", "bandf", {}, "artist", "https://bandf.bandcamp.com"),
            ("soundcloud", "bandf", {}, "artist", "https://soundcloud.com/bandf"),
            ("discogs", "124535", {"type": "master"}, "album", "https://www.discogs.com/master/124535"),
            ("discogs", "124535", {}, "artist", "https://www.discogs.com/artist/124535"),
            ("allmusic", "mn0000", {}, "artist", "https://www.allmusic.com/artist/mn0000"),
            ("allmusic", "mw0000", {}, "album", "https://www.allmusic.com/album/mw0000"),
            ("lastfm", "Band+F", {}, "artist", "https://www.last.fm/music/Band+F"),
            ("wikidata", "Q30", {}, "genre", "https://www.wikidata.org/wiki/Q30"),
            ("musicbrainz", "abc", {}, "artist", "https://musicbrainz.org/artist/abc"),
            ("musicbrainz", "abc", {}, "album", "https://musicbrainz.org/release/abc"),
            ("musicbrainz", "abc", {}, "genre", "https://musicbrainz.org/genre/abc"),
            ("musicbrainz", "abc", {}, "song", "https://musicbrainz.org/recording/abc"),
        ]
        for provider, external_id, extras, kind, expected in cases:
            with self.subTest(provider=provider, kind=kind):
                self.assertEqual(build_url(provider, external_id, extras, kind), expected)
        # A service without a link has no address
        self.assertIsNone(build_url("unknown", "x", {}, "artist"))

    async def test_the_resource_carries_the_address_and_the_source(self) -> None:
        async with self.session() as session:
            band = await self.add_artist(session, "Band K")
            session.add(ArtistExternalId(artist_id=band.id, provider="discogs", external_id="9", extras={"type": "master"},
                                         source="manual"))
            await session.commit()
            band_id: int = band.id
        async with self.session() as session:
            shown = await artist_controller.show(band_id, ArtistService(session, EventHub(present_event), None))
        self.assertEqual(len(shown.external_ids), 1)
        self.assertEqual(shown.external_ids[0].url, "https://www.discogs.com/master/9")

    async def enrich_band(self, band_id: int) -> bool:
        async with self.session() as session:
            artist = await ArtistRepository(session).find(band_id)
            return await ArtistEnrichment(session).enrich(artist)

    async def stored_ids(self, band_id: int) -> dict[tuple[str, str], str | None]:
        # By provider and id, the source of each id of the artist
        async with self.session() as session:
            rows = (await session.exec(select(ArtistExternalId).where(ArtistExternalId.artist_id == band_id))).all()
        found: dict[tuple[str, str], str | None] = {}
        for row in rows:
            found[(row.provider, row.external_id)] = row.source
        return found

    def spotify_relation(self, spotify_id: str) -> dict:
        return {"type": "free streaming", "url": {"resource": "https://open.spotify.com/artist/" + spotify_id}}

    async def test_the_ids_keep_the_module_that_found_them_and_the_record_has_one_entry_per_module(self) -> None:
        self.web.qids = {"mbid-k": "Q50"}
        self.web.relations = {"mbid-k": [self.spotify_relation("sp1")]}
        self.web.entities = {"Q50": {"claims": {"P2722": [{"mainsnak": {"datavalue": {"value": "663"}}}]}}}
        async with self.session() as session:
            band = Artist(name="Band K", musicbrainz_id="mbid-k")
            session.add(band)
            await session.commit()
            band_id: int = band.id
        self.assertTrue(await self.enrich_band(band_id))
        self.assertEqual(await self.stored_ids(band_id), {
            ("wikidata", "Q50"): "musicbrainz",
            ("spotify", "sp1"): "musicbrainz",
            ("deezer", "663"): "wikidata",
        })
        async with self.session() as session:
            enrichment = await EnrichmentRepository(session).find_for("artist", band_id)
        self.assertEqual(sorted(enrichment.modules), ["coverartarchive", "deezer", "musicbrainz", "wikidata"])
        for name, entry in enrichment.modules.items():
            self.assertEqual(entry["status"], "ok", name)
            self.assertIsNone(entry["error"], name)
            self.assertTrue(entry["at"], name)
        self.assertIsNone(enrichment.last_error)

    async def test_an_id_the_module_no_longer_gives_is_removed_and_the_others_stay(self) -> None:
        self.web.qids = {"mbid-l": "Q60"}
        self.web.relations = {"mbid-l": [self.spotify_relation("old")]}
        async with self.session() as session:
            band = Artist(name="Band L", musicbrainz_id="mbid-l")
            session.add(band)
            await session.flush()
            # One set by hand, one from before sources existed: no module may take them away
            session.add(ArtistExternalId(artist_id=band.id, provider="bandcamp", external_id="bandl", source="manual"))
            session.add(ArtistExternalId(artist_id=band.id, provider="soundcloud", external_id="bandl"))
            await session.commit()
            band_id: int = band.id
        self.assertTrue(await self.enrich_band(band_id))
        self.assertIn(("spotify", "old"), await self.stored_ids(band_id))
        # MusicBrainz now links to another Spotify page
        self.web.relations = {"mbid-l": [self.spotify_relation("new")]}
        await cache.clear()
        self.assertTrue(await self.enrich_band(band_id))
        self.assertEqual(await self.stored_ids(band_id), {
            ("wikidata", "Q60"): "musicbrainz",
            ("spotify", "new"): "musicbrainz",
            ("bandcamp", "bandl"): "manual",
            ("soundcloud", "bandl"): None,
        })

    async def test_a_module_that_is_down_takes_nothing_away_and_the_entity_is_due_again(self) -> None:
        self.web.qids = {"mbid-m": "Q70"}
        self.web.relations = {"mbid-m": [self.spotify_relation("sp2")]}
        async with self.session() as session:
            band = Artist(name="Band M", musicbrainz_id="mbid-m")
            session.add(band)
            await session.commit()
            band_id: int = band.id
        self.assertTrue(await self.enrich_band(band_id))
        before: dict[tuple[str, str], str | None] = await self.stored_ids(band_id)
        self.assertEqual(len(before), 2)
        self.web.failing = {"musicbrainz.org"}
        await cache.clear()
        # The others answered, so the look did not break; but it says what failed
        self.assertTrue(await self.enrich_band(band_id))
        self.assertEqual(await self.stored_ids(band_id), before)
        async with self.session() as session:
            enrichment = await EnrichmentRepository(session).find_for("artist", band_id)
        self.assertEqual(enrichment.modules["musicbrainz"]["status"], "error")
        self.assertIn("musicbrainz", enrichment.last_error)
        self.assertIn(enrichment.modules["musicbrainz"]["error"], enrichment.last_error)
        # It is due again as after any failure: a week later
        async with self.session() as session:
            due: list[int] = await ArtistRepository(session).due_ids("es", datetime.now(UTC) + timedelta(days=8), 50)
        self.assertIn(band_id, due)

    async def test_list_row_equals_detail(self) -> None:
        async with self.session() as session:
            artist = await self.add_artist(session, "Band")
            album = await self.add_album(session, artist, "Ready", None)
            album.cover = "0f" + "a" * 38 + ".jpg"
            session.add(Song(title="Ready song", status=SongStatus.READY, album_id=album.id))
            await session.commit()
            album_id: int = album.id
            artist_id: int = artist.id
        async with self.session() as session:
            detail = await album_controller.show(album_id, AlbumService(session, EventHub(present_event), None))
        page = await self.albums_page(50)
        row = [item for item in page.data if item.id == album_id][0]
        self.assertEqual(row.model_dump(), detail.model_dump())
        self.assertTrue(detail.image)
        async with self.session() as session:
            detail_artist = await artist_controller.show(
                artist_id, ArtistService(session, EventHub(present_event), None),
            )
        artists_page = await self.artists_page(50)
        row_artist = [item for item in artists_page.data if item.id == artist_id][0]
        self.assertEqual(row_artist.model_dump(), detail_artist.model_dump())


if __name__ == "__main__":
    unittest.main()
