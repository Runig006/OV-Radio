import ov_radio.testing.test_environment  # noqa: F401

import unittest
from dataclasses import asdict
from pathlib import Path
from typing import Any
from unittest import mock

import httpx

from ov_radio.database.sessions import session_factory
from ov_radio.models.song import InfoStatus
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.songs.song_candidate import SongCandidate
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.file_service import FileService
from ov_radio.testing.catalog_samples import (
    SAMPLE_DURATION,
    create_album,
    create_artist,
    create_song,
    find_song,
    make_external_id,
    save_song_values,
)
from ov_radio.testing.module_test_case import ModuleTestCase

from ..clients.request_pacer import RequestPacer
from ..musicbrainz_module import MusicbrainzModule
from ..tagging.pack_tagger import PackTagger

MODULE_DIR = Path(__file__).resolve().parents[1]
SETTINGS = {
    "contact": "test@example.com",
    "merge_songs": True,
}
MUSICBRAINZ_PROVIDER = "musicbrainz.org"
ARTIST_ID = "aaaaaaaa-0000-0000-0000-000000000001"
OTHER_ARTIST_ID = "aaaaaaaa-0000-0000-0000-000000000002"
MATCH_ID = "11111111-1111-1111-1111-111111111111"
LONG_ID = "22222222-2222-2222-2222-222222222222"
OTHER_ID = "33333333-3333-3333-3333-333333333333"
FORMER_ID = "44444444-4444-4444-4444-444444444444"
PLACED_REF = "local://Ada/Song.opus"
ALBUM_PART = "release:"
ARTIST_PART = "artist:"


async def skip_turn(self: RequestPacer) -> None:
    return None


def make_recording(recording_id: str, title: str, seconds: int, artist_id: str, artist_name: str,
                   album: str | None) -> dict[str, Any]:
    releases = []
    if album is not None:
        releases.append({
            "id": "release-" + recording_id,
            "title": album,
            "status": "Official",
            "date": "2010-01-01",
            "release-group": {
                "id": "group-" + recording_id,
                "title": album,
                "primary-type": "Album",
                "secondary-types": [],
                "first-release-date": "2010-01-01",
            },
        })
    return {
        "id": recording_id,
        "title": title,
        "length": seconds * 1000,
        "first-release-date": "2010-01-01",
        "artist-credit": [{"name": artist_name, "joinphrase": "", "artist": {"id": artist_id, "name": artist_name}}],
        "releases": releases,
    }


class TestCandidateSearch(ModuleTestCase):
    # The web service of MusicBrainz is a fake: a search answers the same recordings unless a part of its query is hidden,
    # a read answers the recording of its id. The songs have no file unless they are given one, and the measured duration
    # is faked too
    MODULE_DIR = MODULE_DIR

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.requests: list[httpx.Request] = []
        self.hidden_parts: list[str] = []
        self.recordings = [
            make_recording(OTHER_ID, "Other", SAMPLE_DURATION, OTHER_ARTIST_ID, "Bo", None),
            make_recording(LONG_ID, "Song", SAMPLE_DURATION + 60, ARTIST_ID, "Ada", "Long Album"),
            make_recording(MATCH_ID, "Song", SAMPLE_DURATION, ARTIST_ID, "Ada", "First Album"),
        ]
        self.artist_id = await create_artist("Ada")

        def build_http_client(owner: object, contact: str) -> httpx.AsyncClient:
            return httpx.AsyncClient(transport=httpx.MockTransport(self.answer), timeout=30)

        patchers = [
            mock.patch.object(RequestPacer, "wait_turn", skip_turn),
            mock.patch.object(PackTagger, "build_http_client", build_http_client),
            mock.patch.object(MusicbrainzModule, "build_http_client", build_http_client),
            mock.patch.object(FileService, "measure_duration", return_value=SAMPLE_DURATION),
        ]
        for patcher in patchers:
            patcher.start()
            self.addCleanup(patcher.stop)

    def answer(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        prefix = "/ws/2/recording/"
        if request.url.path.startswith(prefix):
            recording_id = request.url.path[len(prefix):]
            for recording in self.recordings:
                if recording["id"] == recording_id:
                    return httpx.Response(200, json=recording)
            return httpx.Response(404)
        query = request.url.params["query"]
        for part in self.hidden_parts:
            if part in query:
                return httpx.Response(200, json={"recordings": []})
        return httpx.Response(200, json={"recordings": self.recordings})

    def list_queries(self) -> list[str]:
        queries = []
        for request in self.requests:
            if "query" in request.url.params:
                queries.append(request.url.params["query"])
        return queries

    async def find(self, song_id: int, written: SongHint | None = None) -> list[Any]:
        if written is None:
            written = SongHint()
        async with session_factory() as session:
            return await self.module.find_song_candidates(song_id, written, ModuleContext(session, SETTINGS, {}, None))

    async def pick(self, song_id: int, provider: str, key_type: str, external_id: str) -> None:
        candidate = SongCandidate(
            provider=provider,
            key_type=key_type,
            external_id=external_id,
            title="Song",
            artists=[],
            album=None,
            year=None,
            duration=None,
            note=None,
        )
        async with session_factory() as session:
            await self.module.pick_song_candidate(song_id, candidate, ModuleContext(session, SETTINGS, {}, None))
            await session.commit()

    async def process(self, song_id: int) -> dict[int, str]:
        async with session_factory() as session:
            # The songs that failed, by id, with the error
            processed = await self.module.process_songs([song_id], ModuleContext(session, SETTINGS, {}, None))
            return processed.failed

    async def list_external_ids(self, song_id: int) -> list[tuple[str, str, str, str | None]]:
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
            pairs = []
            for external_id in songs[0].external_ids:
                pairs.append((external_id.provider, external_id.key_type, external_id.external_id, external_id.source))
            return sorted(pairs)

    async def test_the_match_comes_first_then_the_rest_in_the_order_musicbrainz_answered(self) -> None:
        # With its file, the length of the song is compared: the long recording is not a match
        song_id = await create_song("Song", self.artist_id)
        await save_song_values(song_id, {"file": PLACED_REF})

        candidates = await self.find(song_id)

        ids = []
        for candidate in candidates:
            ids.append(candidate.external_id)
        self.assertEqual(ids, [MATCH_ID, OTHER_ID, LONG_ID])
        self.assertEqual(asdict(candidates[0]), {
            "provider": MUSICBRAINZ_PROVIDER,
            "key_type": "recording",
            "external_id": MATCH_ID,
            "title": "Song",
            "artists": ["Ada"],
            "album": "First Album",
            "year": 2010,
            "duration": SAMPLE_DURATION,
            "note": None,
        })
        # The search saves nothing
        self.assertEqual((await find_song(song_id)).info_status, InfoStatus.PENDING)
        self.assertEqual(await self.list_external_ids(song_id), [])

    async def test_without_a_file_nothing_is_matched_and_the_order_is_kept(self) -> None:
        song_id = await create_song("Song", self.artist_id)

        candidates = await self.find(song_id)

        ids = []
        for candidate in candidates:
            ids.append(candidate.external_id)
        self.assertEqual(ids, [OTHER_ID, LONG_ID, MATCH_ID])

    async def test_an_album_that_is_not_found_is_dropped_and_the_artist_searched(self) -> None:
        album_id = await create_album("First Album", self.artist_id, [])
        song_id = await create_song("Song", self.artist_id, album_id)
        await save_song_values(song_id, {"file": PLACED_REF})
        self.hidden_parts = [ALBUM_PART]

        candidates = await self.find(song_id)

        queries = self.list_queries()
        self.assertIn(ALBUM_PART, queries[0])
        self.assertNotIn(ALBUM_PART, queries[1])
        self.assertEqual(candidates[0].external_id, MATCH_ID)

    async def test_an_artist_that_is_not_found_is_dropped_and_the_title_searched_alone(self) -> None:
        song_id = await create_song("Song", self.artist_id)
        await save_song_values(song_id, {"file": PLACED_REF})
        self.hidden_parts = [ARTIST_PART]

        candidates = await self.find(song_id)

        queries = self.list_queries()
        self.assertIn(ARTIST_PART, queries[0])
        self.assertEqual(queries[-1], 'recording:"Song"')
        self.assertEqual(candidates[0].external_id, MATCH_ID)

    async def test_a_song_without_artists_is_searched_by_its_title_and_nothing_is_matched(self) -> None:
        song_id = await create_song("Song")
        await save_song_values(song_id, {"file": PLACED_REF})

        candidates = await self.find(song_id)

        self.assertEqual(self.list_queries()[0], 'recording:"Song"')
        ids = []
        for candidate in candidates:
            ids.append(candidate.external_id)
        self.assertEqual(ids, [OTHER_ID, LONG_ID, MATCH_ID])

    async def test_the_album_the_downloader_guessed_is_searched_as_a_guess(self) -> None:
        song_id = await create_song("Song", None, info_hint={"artists": ["Ada"], "album": "First Album"})
        await save_song_values(song_id, {"file": PLACED_REF})

        candidates = await self.find(song_id)

        self.assertIn('release:"First Album"', self.list_queries()[0])
        self.assertEqual(candidates[0].external_id, MATCH_ID)

    async def test_the_candidates_have_no_is_match(self) -> None:
        song_id = await create_song("Song", self.artist_id)

        candidates = await self.find(song_id)

        self.assertEqual(sorted(asdict(candidates[0]).keys()), [
            "album", "artists", "duration", "external_id", "key_type", "note", "provider", "title", "year",
        ])

    async def test_what_is_written_replaces_the_title_artists_and_album_of_the_song(self) -> None:
        song_id = await create_song("Other title")
        await save_song_values(song_id, {"file": PLACED_REF})
        written = SongHint(
            title="Song",
            artists=["Ada"],
            album="First Album",
        )

        candidates = await self.find(song_id, written)

        query = self.list_queries()[0]
        self.assertIn('recording:"Song"', query)
        self.assertIn(ALBUM_PART, query)
        self.assertEqual(candidates[0].external_id, MATCH_ID)

    async def test_a_song_without_contact_is_refused(self) -> None:
        song_id = await create_song("Song", self.artist_id)
        context_settings = {
            "contact": None,
            "merge_songs": True,
        }

        async with session_factory() as session:
            with self.assertRaisesRegex(ValueError, "The contact setting is empty"):
                await self.module.find_song_candidates(song_id, SongHint(), ModuleContext(session, context_settings, {}, None))

    async def test_the_automatic_search_tags_only_with_the_match(self) -> None:
        song_id = await create_song("Song", self.artist_id)
        await save_song_values(song_id, {"file": PLACED_REF})

        error_by_song_id = await self.process(song_id)

        self.assertEqual(error_by_song_id, {})
        self.assertEqual((await find_song(song_id)).info_status, InfoStatus.TAGGED)
        pairs = await self.list_external_ids(song_id)
        self.assertEqual(len(pairs), 1)
        self.assertEqual(pairs[0][1:3], ("recording", MATCH_ID))

    async def test_the_automatic_search_of_a_song_without_artists_searches_its_title_and_stays_unsure(self) -> None:
        song_id = await create_song("Song")
        await save_song_values(song_id, {"file": PLACED_REF})

        error_by_song_id = await self.process(song_id)

        self.assertEqual(error_by_song_id, {})
        self.assertEqual(self.list_queries()[0], 'recording:"Song"')
        self.assertEqual((await find_song(song_id)).info_status, InfoStatus.UNSURE)
        self.assertEqual(await self.list_external_ids(song_id), [])

    async def test_a_picked_recording_is_read_and_not_searched(self) -> None:
        song_id = await create_song("Song", self.artist_id)
        await self.pick(song_id, MUSICBRAINZ_PROVIDER, "recording", LONG_ID)

        self.assertEqual((await find_song(song_id)).info_status, InfoStatus.PENDING)
        self.assertEqual(await self.list_external_ids(song_id), [(MUSICBRAINZ_PROVIDER, "recording", LONG_ID, "manual")])

        error_by_song_id = await self.process(song_id)

        self.assertEqual(error_by_song_id, {})
        # The length does not match, but the user chose it: it is read, never searched
        self.assertEqual(self.list_queries(), [])
        self.assertEqual((await find_song(song_id)).info_status, InfoStatus.TAGGED)
        self.assertEqual(await self.list_external_ids(song_id), [(MUSICBRAINZ_PROVIDER, "recording", LONG_ID, "manual")])

    async def test_a_pick_replaces_the_former_recording(self) -> None:
        former = make_external_id(MUSICBRAINZ_PROVIDER, "recording", FORMER_ID)
        former["source"] = "musicbrainz"
        youtube = make_external_id("youtube.com", "id", "dQw4w9WgXcQ")
        song_id = await create_song("Song", self.artist_id, external_ids=[former, youtube])

        await self.pick(song_id, MUSICBRAINZ_PROVIDER, "recording", MATCH_ID)

        self.assertEqual(await self.list_external_ids(song_id), [
            (MUSICBRAINZ_PROVIDER, "recording", MATCH_ID, "manual"),
            ("youtube.com", "id", "dQw4w9WgXcQ", "test"),
        ])

    async def test_a_recording_of_another_song_is_not_picked(self) -> None:
        holder = make_external_id(MUSICBRAINZ_PROVIDER, "recording", MATCH_ID)
        holder_id = await create_song("Holder", self.artist_id, external_ids=[holder])
        song_id = await create_song("Song", self.artist_id)

        with self.assertRaisesRegex(ValueError, f"Song {holder_id} already has that recording"):
            await self.pick(song_id, MUSICBRAINZ_PROVIDER, "recording", MATCH_ID)
        self.assertEqual(await self.list_external_ids(song_id), [])

    async def test_the_automatic_search_of_a_variant_searches_nothing_and_asks_for_the_original(self) -> None:
        song_id = await create_song("Song", self.artist_id)
        await save_song_values(song_id, {"file": PLACED_REF, "variant": "nightcore"})

        error_by_song_id = await self.process(song_id)

        self.assertEqual(error_by_song_id, {})
        self.assertEqual(self.requests, [])
        song = await find_song(song_id)
        self.assertEqual(song.info_status, InfoStatus.UNSURE)
        self.assertEqual(song.module_comments[self.module.name], "A nightcore version of another song: pick the original by hand")

    async def test_a_variant_takes_the_info_of_the_picked_original_but_none_of_its_ids(self) -> None:
        # The original is in the library with that recording: the variant cannot have it, and is not merged with it
        holder = make_external_id(MUSICBRAINZ_PROVIDER, "recording", MATCH_ID)
        original_id = await create_song("Song", self.artist_id, external_ids=[holder])
        song_id = await create_song("Nightcore title")
        await save_song_values(song_id, {"variant": "nightcore", "module_comments": {self.module.name: "A doubt"}})

        await self.pick(song_id, MUSICBRAINZ_PROVIDER, "recording", MATCH_ID)

        self.assertEqual(self.list_queries(), [])
        async with session_factory() as session:
            song = (await SongService(session).find_by_ids([song_id]))[0]
        self.assertEqual(song.info_status, InfoStatus.TAGGED)
        self.assertEqual(song.title, "Song")
        self.assertEqual(song.variant, "nightcore")
        self.assertEqual(song.artist_songs[0].artist.name, "Ada")
        self.assertEqual(song.module_comments, None)
        self.assertEqual(await self.list_external_ids(song_id), [])
        self.assertIsNone((await find_song(original_id)).deleted_at)

    async def test_only_a_recording_can_be_picked(self) -> None:
        song_id = await create_song("Song", self.artist_id)

        with self.assertRaisesRegex(ValueError, "is not a recording"):
            await self.pick(song_id, MUSICBRAINZ_PROVIDER, "release-group", MATCH_ID)
        with self.assertRaisesRegex(ValueError, "is not a recording"):
            await self.pick(song_id, MUSICBRAINZ_PROVIDER, "recording", "not-an-id")
        with self.assertRaisesRegex(ValueError, "is not a recording"):
            await self.pick(song_id, "spotify.com", "track", "0123456789012345678901")


if __name__ == "__main__":
    unittest.main()
