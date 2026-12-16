import asyncio
import unittest
import uuid
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from typing import Any
from unittest import mock

import httpx
from sqlalchemy import select

from ov_radio.database import get_session
from ov_radio.main import create_app
from ov_radio.memory_models.album_credit import AlbumCredit
from ov_radio.memory_models.artist_credit import ArtistCredit
from ov_radio.memory_models.song_info import SongInfo
from ov_radio.memory_models.sync_job import SyncJob
from ov_radio.models.album import Album
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.playlist import Playlist
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.song import FileStatus, InfoStatus, SongOrigin
from ov_radio.modules.base.loader import get_module_registry
from ov_radio.modules.base.not_found_error import NotFoundError
from ov_radio.modules.base.permanent_error import PermanentError
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.song_intake import SongIntake
from ov_radio.workers.system.file_placement_worker import FilePlacementWorker
from ov_radio.workers.playlist_syncer import PlaylistSyncer
from ov_radio.workers.sync_queue import SyncQueue
from ov_radio.workers.sync_worker import SyncWorker
from tests.auth_support import log_in_as_admin
from tests.fake_audio_converter import FakeAudioConverter
from tests.fake_opus_tags import TAGS_MARK, FakeOpusTags
from tests.sync_support import FILE_CONTENT, WAIT_LIMIT, SyncDatabaseCase

PLUGINS_DIR = Path("tests/fixtures/downloader/plugins").resolve()
WORKER_LOGGER = "ov_radio.workers.sync_worker"
QUEUE_LOGGER = "ov_radio.workers.sync_queue"
SYNCER_LOGGER = "ov_radio.workers.playlist_syncer"


def make_source(ids: list[str], **fields: Any) -> dict[str, Any]:
    # A source entry as the system stores it, for the type "fake"
    source = {
        "id": str(uuid.uuid4()),
        "type": "fake",
        "ref": {"ids": ids},
        "options": {"quality": "high", "limit": 5},
        "sync_deletes": False,
        "sync_interval_hours": None,
        "synced_at": None,
        "attempted_at": None,
        "last_error": None,
    }
    source.update(fields)
    return source


class ConcurrencyProbe:
    # Counts the syncs that run at the same time; every one holds for a moment so they overlap
    def __init__(self) -> None:
        self.active = 0
        self.maximum = 0

    async def hold(self, source: dict[str, Any]) -> None:
        self.active += 1
        self.maximum = max(self.maximum, self.active)
        try:
            await asyncio.sleep(0.05)
        finally:
            self.active -= 1


class SyncCase(SyncDatabaseCase):
    # The fake module plugin over the scratch database

    async def asyncSetUp(self) -> None:
        await self.open_database(PLUGINS_DIR)
        self.registry = get_module_registry()
        self.module = self.registry.get("fake_source").instance
        self.downloader = self.module.downloader
        self.downloader.session_factory = self.plain
        self.downloader.work_dir = self.work_dir / "fake"
        self.sync_queue = SyncQueue()
        self.worker = SyncWorker(self.plain, self.registry, self.sync_queue, retry_delays=(0.0, 0.0, 0.0))

    async def run_job(self, job: SyncJob) -> None:
        # What a slot does with a job taken from the queue
        self.sync_queue.add(job)
        taken = await self.sync_queue.get()
        try:
            await self.worker.run_job(taken)
        finally:
            self.sync_queue.finish(taken)

    async def add_song(self, key: str) -> int:
        # A song the way a module adds it
        file_path = self.work_dir / f"{key}.opus"
        file_path.write_bytes(FILE_CONTENT)
        async with self.plain() as session:
            return await SongIntake(session).add("fake", key, {"id": key}, file_path, SongInfo(title=f"Title {key}"), SongOrigin.SINGLE_DOWNLOAD, "fake_source")


class TestSongIntake(SyncCase):
    async def test_the_variant_of_the_info_is_the_variant_of_the_song(self) -> None:
        file_path = self.work_dir / "variant.opus"
        file_path.write_bytes(FILE_CONTENT)
        async with self.plain() as session:
            song_id = await SongIntake(session).add("fake", "v", {"id": "v"}, file_path, SongInfo(title="Luna", variant="Live"), SongOrigin.SINGLE_DOWNLOAD, "fake_source")
        song = await self.load_song(song_id)
        self.assertEqual(song.variant, "Live")
        self.assertEqual(song.title, "Luna")

    async def test_add_makes_a_pending_song_with_its_file_in_temp(self) -> None:
        file_path = self.work_dir / "a.opus"
        file_path.write_bytes(FILE_CONTENT)
        info = SongInfo(
            title="Luna",
            artists=[ArtistCredit(name="Camilo", role="main", is_primary=True)],
            album=AlbumCredit(name="Mis manos", year=2026),
            duration=215,
            raw="Camilo - Luna (Official Video)",
            trust="parsed",
        )
        async with self.plain() as session:
            song_id = await SongIntake(session).add("fake", "a", {"id": "a"}, file_path, info, SongOrigin.PLAYLIST_SYNC, "fake_source")

        song = await self.load_song(song_id)
        self.assertEqual(song.title, "Luna")
        self.assertEqual(song.duration, 215)
        self.assertEqual(song.file_status, FileStatus.PENDING)
        self.assertEqual(song.info_status, InfoStatus.PENDING)
        self.assertEqual(song.origin, SongOrigin.PLAYLIST_SYNC)
        self.assertTrue(song.file.startswith("temp://"))
        self.assertTrue(song.file.endswith(".opus"))
        self.assertEqual(song.info_hint, info.to_dict())
        self.assertEqual(SongInfo.from_dict(song.info_hint), info)
        self.assertEqual(len(song.external_ids), 1)
        external_id = song.external_ids[0]
        self.assertEqual((external_id.provider, external_id.external_id, external_id.source), ("fake", "a", "fake_source"))
        self.assertEqual(external_id.extras, {"id": "a"})

        # The file moved to temp and the placement worker was told
        self.assertFalse(file_path.exists())
        self.assertEqual(len(await self.list_keys(self.staging)), 1)
        self.assertEqual(self.change_queue.drain(), {("Song", song_id)})

    async def test_the_title_falls_back_to_the_raw_string_and_then_to_the_key(self) -> None:
        first = self.work_dir / "a.opus"
        first.write_bytes(FILE_CONTENT)
        second = self.work_dir / "b.opus"
        second.write_bytes(FILE_CONTENT)
        async with self.plain() as session:
            intake = SongIntake(session)
            raw_id = await intake.add("fake", "a", {}, first, SongInfo(raw="raw title"), SongOrigin.SINGLE_DOWNLOAD, "fake_source")
            key_id = await intake.add("fake", "b", {}, second, SongInfo(), SongOrigin.SINGLE_DOWNLOAD, "fake_source")

        self.assertEqual((await self.load_song(raw_id)).title, "raw title")
        self.assertEqual((await self.load_song(key_id)).title, "b")

    async def test_a_known_song_gives_its_id_and_the_file_goes_away(self) -> None:
        first_id = await self.add_song("a")
        self.change_queue.drain()
        file_path = self.work_dir / "again.opus"
        file_path.write_bytes(FILE_CONTENT)
        async with self.plain() as session:
            second_id = await SongIntake(session).add("fake", "a", {"id": "a"}, file_path, SongInfo(title="Other"), SongOrigin.SINGLE_DOWNLOAD, "fake_source")

        self.assertEqual(second_id, first_id)
        self.assertEqual(await self.count_songs(), 1)
        self.assertFalse(file_path.exists())
        self.assertEqual(len(await self.list_keys(self.staging)), 1)
        self.assertEqual(self.change_queue.drain(), set())
        self.assertEqual((await self.load_song(first_id)).title, "Title a")

    async def test_find(self) -> None:
        song_id = await self.add_song("a")
        async with self.plain() as session:
            intake = SongIntake(session)
            self.assertEqual(await intake.find("fake", "a"), song_id)
            self.assertIsNone(await intake.find("fake", "b"))
            self.assertIsNone(await intake.find("other", "a"))

    async def test_the_race_on_the_unique_external_id_is_not_an_error(self) -> None:
        # Another sync saved the same video between the find and the save: the find of the intake saw nothing
        existing_id = await self.add_song("a")
        self.change_queue.drain()
        file_path = self.work_dir / "late.opus"
        file_path.write_bytes(FILE_CONTENT)
        async with self.plain() as session:
            intake = SongIntake(session)
            blind_find = mock.AsyncMock(side_effect=[None, existing_id])
            with mock.patch.object(intake, "find", blind_find):
                song_id = await intake.add("fake", "a", {"id": "a"}, file_path, SongInfo(title="Late"), SongOrigin.SINGLE_DOWNLOAD, "fake_source")

        self.assertEqual(song_id, existing_id)
        self.assertEqual(blind_find.await_count, 2)
        self.assertEqual(await self.count_songs(), 1)

        # The file the loser staged is gone, the winner's stays; nothing is queued twice
        self.assertEqual(len(await self.list_keys(self.staging)), 1)
        self.assertEqual(self.change_queue.drain(), set())

    async def test_an_integrity_error_that_is_not_the_race_is_raised(self) -> None:
        file_path = self.work_dir / "x.opus"
        file_path.write_bytes(FILE_CONTENT)
        async with self.plain() as session:
            intake = SongIntake(session)
            with mock.patch.object(intake, "find", mock.AsyncMock(return_value=None)):
                await intake.add("fake", "x", {}, file_path, SongInfo(), SongOrigin.SINGLE_DOWNLOAD, "fake_source")
                other_path = self.work_dir / "y.opus"
                other_path.write_bytes(FILE_CONTENT)
                with self.assertRaises(Exception):
                    await intake.add("fake", "x", {}, other_path, SongInfo(), SongOrigin.SINGLE_DOWNLOAD, "fake_source")

    async def test_a_file_the_staging_refuses_is_an_error_and_makes_no_song(self) -> None:
        file_path = self.work_dir / "a.txt"
        file_path.write_bytes(FILE_CONTENT)
        async with self.plain() as session:
            with self.assertRaises(ValueError) as context:
                await SongIntake(session).add("fake", "a", {}, file_path, SongInfo(), SongOrigin.SINGLE_DOWNLOAD, "fake_source")

        self.assertIn("extension not allowed: .txt", str(context.exception))
        self.assertEqual(await self.count_songs(), 0)

    async def test_the_converted_file_is_what_gets_staged_at_the_bitrate_of_the_setting(self) -> None:
        await self.set_setting("audio.opus_bitrate", "96k")
        file_path = self.work_dir / "a.webm"
        file_path.write_bytes(FILE_CONTENT)
        async with self.plain() as session:
            song_id = await SongIntake(session).add("fake", "a", {}, file_path, SongInfo(), SongOrigin.SINGLE_DOWNLOAD, "fake_source")

        self.assertEqual(FakeAudioConverter.converted, [file_path])
        self.assertEqual(FakeAudioConverter.bitrates, ["96k"])
        song = await self.load_song(song_id)
        self.assertTrue(song.file.endswith(".opus"))
        self.assertEqual(await self.list_keys(self.staging), [song.file.removeprefix("temp://")])

    async def test_a_file_the_converter_refuses_is_an_error_and_makes_no_song(self) -> None:
        file_path = self.work_dir / "a.webm"
        file_path.write_bytes(FILE_CONTENT)
        refusal = PermanentError("a.webm has no audio stream")
        async with self.plain() as session:
            with mock.patch.object(FakeAudioConverter, "normalize", side_effect=refusal):
                with self.assertRaises(PermanentError):
                    await SongIntake(session).add("fake", "a", {}, file_path, SongInfo(), SongOrigin.SINGLE_DOWNLOAD, "fake_source")

        self.assertEqual(await self.count_songs(), 0)
        self.assertEqual(await self.list_keys(self.staging), [])

    async def test_find_staged_files_only_gives_the_files_songs_wait_with(self) -> None:
        pending_id = await self.add_song("a")
        await self.make_song("placed", FileStatus.PLACED, "local://x/y.opus")
        await self.make_song("nofile", FileStatus.FAILED, None)

        async with self.plain() as session:
            staged = await SongIntake(session).find_staged_files()

        pending = await self.load_song(pending_id)
        self.assertEqual(staged, {pending.file})

    async def test_cleanup_with_the_staged_files_keeps_the_ones_of_pending_songs(self) -> None:
        pending_id = await self.add_song("a")
        orphan_file = self.work_dir / "orphan.opus"
        orphan_file.write_bytes(FILE_CONTENT)
        orphan_ref = await self.staging.stage(orphan_file)
        later = datetime.now(UTC) + timedelta(days=30)

        async with self.plain() as session:
            keep = await SongIntake(session).find_staged_files()
        removed = await self.staging.cleanup(timedelta(hours=24), keep, later)

        # The orphan is old enough and goes; the pending song keeps its file
        self.assertEqual(removed, 1)
        pending = await self.load_song(pending_id)
        self.assertTrue(await self.service.exists(pending.file))
        self.assertFalse(await self.service.exists(orphan_ref))


class TestApplySource(SyncCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        self.s1 = str(uuid.uuid4())
        self.s2 = str(uuid.uuid4())
        self.songs: dict[str, int] = {}
        for key in ("a", "b", "c", "d", "e", "m"):
            self.songs[key] = await self.make_song(key)

    async def make_list(self, sync_deletes: bool = False) -> int:
        sources = [make_source(["a"], id=self.s1, sync_deletes=sync_deletes), make_source(["b"], id=self.s2, sync_deletes=True)]
        return await self.make_playlist(sources)

    async def apply(self, playlist_id: int, source_id: str, keys: list[str], complete: bool = True) -> None:
        song_ids: list[int] = []
        for key in keys:
            song_ids.append(self.songs[key])
        async with self.plain() as session:
            await PlaylistService(session).apply_source(playlist_id, source_id, song_ids, complete)

    def rows(self, *entries: tuple[str, str | None]) -> list[tuple[int, str | None]]:
        result: list[tuple[int, str | None]] = []
        for key, source_id in entries:
            result.append((self.songs[key], source_id))
        return result

    async def test_missing_songs_are_appended_in_source_order(self) -> None:
        playlist_id = await self.make_list()
        await self.apply(playlist_id, self.s1, ["c", "a", "b"])

        self.assertEqual(await self.read_rows(playlist_id), self.rows(("c", self.s1), ("a", self.s1), ("b", self.s1)))

    async def test_rows_already_there_keep_their_place(self) -> None:
        playlist_id = await self.make_list()
        await self.add_playlist_row(playlist_id, self.songs["m"], 0, None)
        await self.add_playlist_row(playlist_id, self.songs["a"], 1, self.s1)
        await self.add_playlist_row(playlist_id, self.songs["b"], 2, self.s1)
        await self.apply(playlist_id, self.s1, ["b", "a", "c"])

        # a and b do not move although the source lists them the other way round; c goes last
        self.assertEqual(await self.read_rows(playlist_id), self.rows(("m", None), ("a", self.s1), ("b", self.s1), ("c", self.s1)))

    async def test_sort_values_are_consecutive_after_a_removal(self) -> None:
        playlist_id = await self.make_list(sync_deletes=True)
        for sort, key in enumerate(("a", "b", "c")):
            await self.add_playlist_row(playlist_id, self.songs[key], sort * 5, self.s1)
        await self.apply(playlist_id, self.s1, ["a", "c"])

        async with self.plain() as session:
            sorts = (await session.scalars(select(PlaylistSong.sort).where(PlaylistSong.playlist_id == playlist_id).order_by(PlaylistSong.sort))).all()
        self.assertEqual(list(sorts), [0, 1])

    async def test_nothing_is_removed_without_sync_deletes(self) -> None:
        playlist_id = await self.make_list(sync_deletes=False)
        await self.add_playlist_row(playlist_id, self.songs["a"], 0, self.s1)
        await self.add_playlist_row(playlist_id, self.songs["b"], 1, self.s1)
        await self.apply(playlist_id, self.s1, ["a"])

        self.assertEqual(await self.read_rows(playlist_id), self.rows(("a", self.s1), ("b", self.s1)))

    async def test_rows_that_left_the_source_go_with_sync_deletes_and_complete(self) -> None:
        playlist_id = await self.make_list(sync_deletes=True)
        await self.add_playlist_row(playlist_id, self.songs["a"], 0, self.s1)
        await self.add_playlist_row(playlist_id, self.songs["b"], 1, self.s1)
        await self.add_playlist_row(playlist_id, self.songs["c"], 2, self.s1)
        await self.apply(playlist_id, self.s1, ["a", "c", "d"])

        self.assertEqual(await self.read_rows(playlist_id), self.rows(("a", self.s1), ("c", self.s1), ("d", self.s1)))

    async def test_nothing_is_removed_when_the_listing_is_not_complete(self) -> None:
        playlist_id = await self.make_list(sync_deletes=True)
        await self.add_playlist_row(playlist_id, self.songs["a"], 0, self.s1)
        await self.add_playlist_row(playlist_id, self.songs["b"], 1, self.s1)
        await self.apply(playlist_id, self.s1, ["a", "c"], complete=False)

        self.assertEqual(await self.read_rows(playlist_id), self.rows(("a", self.s1), ("b", self.s1), ("c", self.s1)))

    async def test_manual_rows_and_other_sources_are_never_touched(self) -> None:
        playlist_id = await self.make_list(sync_deletes=True)
        await self.add_playlist_row(playlist_id, self.songs["m"], 0, None)
        await self.add_playlist_row(playlist_id, self.songs["a"], 1, self.s2)
        await self.add_playlist_row(playlist_id, self.songs["b"], 2, self.s1)
        await self.add_playlist_row(playlist_id, self.songs["m"], 3, self.s1)

        # The source now holds only c: its own rows b and m go, the manual m and the row of the other source stay
        await self.apply(playlist_id, self.s1, ["c"])

        self.assertEqual(await self.read_rows(playlist_id), self.rows(("m", None), ("a", self.s2), ("c", self.s1)))

    async def test_a_song_that_is_already_there_by_hand_is_still_added_for_the_source(self) -> None:
        playlist_id = await self.make_list()
        await self.add_playlist_row(playlist_id, self.songs["a"], 0, None)
        await self.apply(playlist_id, self.s1, ["a"])

        self.assertEqual(await self.read_rows(playlist_id), self.rows(("a", None), ("a", self.s1)))

    async def test_duplicates_are_compared_as_multisets(self) -> None:
        playlist_id = await self.make_list(sync_deletes=True)
        await self.add_playlist_row(playlist_id, self.songs["a"], 0, self.s1)

        # The source holds a twice and b: one a is there, the second a and b are added
        await self.apply(playlist_id, self.s1, ["a", "a", "b"])
        self.assertEqual(await self.read_rows(playlist_id), self.rows(("a", self.s1), ("a", self.s1), ("b", self.s1)))

        # Applied again nothing changes
        await self.apply(playlist_id, self.s1, ["a", "a", "b"])
        self.assertEqual(await self.read_rows(playlist_id), self.rows(("a", self.s1), ("a", self.s1), ("b", self.s1)))

        # The source holds a once now: one of the two rows of a goes
        await self.apply(playlist_id, self.s1, ["a", "b"])
        self.assertEqual(await self.read_rows(playlist_id), self.rows(("a", self.s1), ("b", self.s1)))

    async def test_an_unknown_playlist_or_source_is_not_found(self) -> None:
        playlist_id = await self.make_list()

        with self.assertRaises(NotFoundError) as context:
            await self.apply(9999, self.s1, ["a"])
        self.assertIn("Playlist 9999", str(context.exception))
        with self.assertRaises(NotFoundError) as context:
            await self.apply(playlist_id, "nope", ["a"])
        self.assertIn("Source nope", str(context.exception))
        self.assertEqual(await self.read_rows(playlist_id), [])


class TestSourceValidation(SyncCase):
    async def save(self, items: list[dict[str, Any]]) -> list[Playlist]:
        async with self.tracked() as session:
            return await PlaylistService(session).save(items)

    async def new_playlist(self, sources: list[dict[str, Any]] | None) -> list[dict[str, Any]]:
        models = await self.save([{"user_id": self.user_id, "name": "list", "public": False, "sources": sources}])
        return models[0].sources

    async def test_id_is_generated_and_everything_is_defaulted(self) -> None:
        sources = await self.new_playlist([{"type": "fake", "ref": {"ids": ["a"]}}])

        self.assertEqual(len(sources), 1)
        self.assertEqual(str(uuid.UUID(sources[0]["id"])), sources[0]["id"])
        self.assertEqual(
            sources[0],
            {
                "id": sources[0]["id"],
                "type": "fake",
                "ref": {"ids": ["a"]},
                "options": {"quality": "high", "limit": 5},
                "sync_deletes": False,
                "sync_interval_hours": None,
                "synced_at": None,
                "attempted_at": None,
                "last_error": None,
            },
        )

    async def test_a_given_id_and_valid_options_are_kept(self) -> None:
        sources = await self.new_playlist(
            [{"id": "my-id", "type": "fake", "ref": {"ids": ["a"]}, "options": {"quality": "low"}, "sync_deletes": True, "sync_interval_hours": 6}]
        )

        self.assertEqual(sources[0]["id"], "my-id")
        self.assertEqual(sources[0]["options"], {"quality": "low", "limit": 5})
        self.assertIs(sources[0]["sync_deletes"], True)
        self.assertEqual(sources[0]["sync_interval_hours"], 6)

    async def test_the_stored_source_is_what_the_database_has(self) -> None:
        playlist_id = (await self.save([{"user_id": self.user_id, "name": "l", "public": False, "sources": [{"type": "fake", "ref": {"ids": ["a"]}}]}]))[0].id

        self.assertEqual((await self.read_sources(playlist_id))[0]["type"], "fake")

    async def check_invalid(self, source: dict[str, Any], message_part: str) -> None:
        with self.assertRaises(ValueError) as context:
            await self.new_playlist([source])
        self.assertIn(message_part, str(context.exception))

    async def test_unknown_type_is_rejected(self) -> None:
        await self.check_invalid({"type": "nothing", "ref": {}}, "'nothing'")
        await self.check_invalid({"ref": {}}, "needs a type")

    async def test_options_are_checked_like_module_settings(self) -> None:
        await self.check_invalid({"type": "fake", "ref": {"ids": []}, "options": {"nope": 1}}, "unknown key 'nope'")
        await self.check_invalid({"type": "fake", "ref": {"ids": []}, "options": {"limit": 0}}, "at least")
        await self.check_invalid({"type": "fake", "ref": {"ids": []}, "options": {"limit": 11}}, "at most")
        await self.check_invalid({"type": "fake", "ref": {"ids": []}, "options": {"limit": "3"}}, "integer")
        await self.check_invalid({"type": "fake", "ref": {"ids": []}, "options": {"quality": "medium"}}, "one of")
        await self.check_invalid({"type": "fake", "ref": {"ids": []}, "options": []}, "options of a source must be an object")

    async def test_interval_must_be_one_or_more_or_empty(self) -> None:
        for interval in (0, -1, True, "6", 1.5):
            await self.check_invalid({"type": "fake", "ref": {"ids": []}, "sync_interval_hours": interval}, "sync_interval_hours")
        sources = await self.new_playlist([{"type": "fake", "ref": {"ids": []}, "sync_interval_hours": 1}])
        self.assertEqual(sources[0]["sync_interval_hours"], 1)

    async def test_ref_and_flags_have_their_types(self) -> None:
        await self.check_invalid({"type": "fake", "ref": "a"}, "ref of a source must be an object")
        await self.check_invalid({"type": "fake"}, "ref of a source must be an object")
        await self.check_invalid({"type": "fake", "ref": {}, "sync_deletes": "yes"}, "sync_deletes")
        await self.check_invalid({"id": 5, "type": "fake", "ref": {}}, "id of a source")

    async def test_a_source_id_used_twice_is_rejected(self) -> None:
        source = {"id": "same", "type": "fake", "ref": {"ids": []}}
        with self.assertRaises(ValueError) as context:
            await self.new_playlist([source, dict(source)])
        self.assertIn("used twice", str(context.exception))

    async def test_a_client_value_for_the_system_fields_is_ignored_on_a_new_source(self) -> None:
        sources = await self.new_playlist([{"type": "fake", "ref": {"ids": []}, "synced_at": "2020-01-01T00:00:00+00:00", "last_error": "forged"}])

        self.assertIsNone(sources[0]["synced_at"])
        self.assertIsNone(sources[0]["last_error"])

        forged = await self.new_playlist([{"type": "fake", "ref": {"ids": []}, "attempted_at": "2020-01-01T00:00:00+00:00"}])
        self.assertIsNone(forged[0]["attempted_at"])

    async def test_the_stored_attempted_at_is_kept_on_update(self) -> None:
        stored = make_source(["a"], attempted_at="2026-12-15T11:00:00+00:00")
        playlist_id = await self.make_playlist([stored])
        sent = dict(stored)
        sent["attempted_at"] = "1999-01-01T00:00:00+00:00"
        models = await self.save([{"id": playlist_id, "sources": [sent]}])
        self.assertEqual(models[0].sources[0]["attempted_at"], "2026-12-15T11:00:00+00:00")

    async def test_the_stored_system_fields_are_kept_on_update(self) -> None:
        stored = make_source(["a"], synced_at="2026-12-15T10:00:00+00:00", last_error="old error")
        playlist_id = await self.make_playlist([stored])

        # The client sends the source back with other values for what only the system writes
        sent = dict(stored)
        sent["synced_at"] = "1999-01-01T00:00:00+00:00"
        sent["last_error"] = None
        sent["sync_deletes"] = True
        models = await self.save([{"id": playlist_id, "sources": [sent]}])

        self.assertEqual(models[0].sources[0]["synced_at"], "2026-12-15T10:00:00+00:00")
        self.assertEqual(models[0].sources[0]["last_error"], "old error")
        self.assertIs(models[0].sources[0]["sync_deletes"], True)

    async def test_a_new_source_in_an_existing_playlist_starts_clean(self) -> None:
        stored = make_source(["a"], synced_at="2026-12-15T10:00:00+00:00")
        playlist_id = await self.make_playlist([stored])
        added = {"type": "fake", "ref": {"ids": ["b"]}, "synced_at": "2030-01-01T00:00:00+00:00"}
        models = await self.save([{"id": playlist_id, "sources": [stored, added]}])

        self.assertEqual(models[0].sources[0]["synced_at"], "2026-12-15T10:00:00+00:00")
        self.assertIsNone(models[0].sources[1]["synced_at"])

    async def test_a_disabled_module_still_has_its_type_accepted(self) -> None:
        await self.set_setting("modules.fake_source.enabled", False)
        sources = await self.new_playlist([{"type": "fake", "ref": {"ids": []}}])

        self.assertEqual(sources[0]["type"], "fake")

    async def test_no_sources_and_missing_sources_pass(self) -> None:
        self.assertIsNone(await self.new_playlist(None))
        stored = make_source(["a"])
        playlist_id = await self.make_playlist([stored])
        models = await self.save([{"id": playlist_id, "name": "renamed"}])

        self.assertEqual(models[0].sources, [stored])


class TestSyncQueue(SyncCase):
    def make_job(self, source: dict[str, Any], playlist_id: int | None = 1) -> SyncJob:
        return SyncJob(playlist_id=playlist_id, source=source, origin=SongOrigin.PLAYLIST_SYNC)

    async def test_the_same_source_is_not_queued_twice(self) -> None:
        source = make_source(["a"])
        self.assertTrue(self.sync_queue.add(self.make_job(source)))

        with self.assertLogs(QUEUE_LOGGER, level="INFO") as logs:
            self.assertFalse(self.sync_queue.add(self.make_job(source)))
        self.assertIn("already queued or running", logs.output[0])
        self.assertEqual(self.sync_queue.queue.qsize(), 1)

    async def test_while_it_runs_it_is_not_queued_either_and_afterwards_it_is(self) -> None:
        source = make_source(["a"])
        self.sync_queue.add(self.make_job(source))
        job = await self.sync_queue.get()

        self.assertTrue(self.sync_queue.is_busy(job))
        with self.assertLogs(QUEUE_LOGGER, level="INFO"):
            self.assertFalse(self.sync_queue.add(self.make_job(source)))
        self.sync_queue.finish(job)
        self.assertFalse(self.sync_queue.is_busy(job))
        self.assertTrue(self.sync_queue.add(self.make_job(source)))

    async def test_other_sources_do_not_block_each_other(self) -> None:
        self.assertTrue(self.sync_queue.add(self.make_job(make_source(["a"]))))
        self.assertTrue(self.sync_queue.add(self.make_job(make_source(["a"]))))

    async def test_without_playlist_the_type_and_the_ref_are_the_key(self) -> None:
        first = make_source(["a", "b"])
        same_ref = make_source(["a", "b"])
        other_ref = make_source(["a"])

        self.assertTrue(self.sync_queue.add(self.make_job(first, None)))
        with self.assertLogs(QUEUE_LOGGER, level="INFO"):
            self.assertFalse(self.sync_queue.add(self.make_job(same_ref, None)))
        self.assertTrue(self.sync_queue.add(self.make_job(other_ref, None)))

    async def test_the_key_of_a_ref_does_not_depend_on_the_order_of_its_keys(self) -> None:
        first = make_source([], ref={"a": 1, "b": 2})
        second = make_source([], ref={"b": 2, "a": 1})

        self.assertEqual(self.make_job(first, None).make_key(), self.make_job(second, None).make_key())


class TestSyncWorker(SyncCase):
    async def make_job(self, ids: list[str], **fields: Any) -> tuple[SyncJob, int]:
        # A job of a playlist that has the source
        source = make_source(ids, **fields)
        playlist_id = await self.make_playlist([source])
        return SyncJob(playlist_id=playlist_id, source=source, origin=SongOrigin.PLAYLIST_SYNC), playlist_id

    async def test_a_sync_brings_the_songs_and_marks_the_source(self) -> None:
        job, playlist_id = await self.make_job(["a", "b"], last_error="old error")
        before = datetime.now(UTC)
        await self.run_job(job)
        after = datetime.now(UTC)

        # Songs, in the playlist, as a playlist sync
        rows = await self.read_rows(playlist_id)
        self.assertEqual(len(rows), 2)
        song = await self.load_song(rows[0][0])
        self.assertEqual(song.origin, SongOrigin.PLAYLIST_SYNC)
        self.assertEqual(song.file_status, FileStatus.PENDING)
        self.assertEqual(rows[0][1], job.source["id"])

        # synced_at is now, in UTC; the error of before is gone
        source = (await self.read_sources(playlist_id))[0]
        synced_at = datetime.fromisoformat(source["synced_at"])
        self.assertEqual(synced_at.utcoffset(), timedelta(0))
        self.assertTrue(before <= synced_at <= after)
        self.assertIsNone(source["last_error"])
        self.assertEqual(source["attempted_at"], source["synced_at"])

        # The downloader got the whole source, the playlist and the settings of its module
        self.assertEqual(len(self.downloader.calls), 1)
        called_source, called_playlist, called_settings = self.downloader.calls[0]
        self.assertEqual(called_source, job.source)
        self.assertEqual(called_playlist, playlist_id)
        self.assertEqual(called_settings, {})

    async def test_a_job_without_playlist_makes_single_downloads_and_writes_nothing(self) -> None:
        source = make_source(["a"])
        await self.run_job(SyncJob(playlist_id=None, source=source, origin=SongOrigin.SINGLE_DOWNLOAD))

        key_song = await self.load_song(await self.find_song_id("a"))
        self.assertEqual(key_song.origin, SongOrigin.SINGLE_DOWNLOAD)
        self.assertEqual(self.downloader.calls[0][1], None)

    async def find_song_id(self, key: str) -> int:
        async with self.plain() as session:
            song_id = await SongIntake(session).find("fake", key)
        self.assertIsNotNone(song_id)
        return song_id

    async def check_fails_at_once(self, outcome: str, error_text: str) -> None:
        # The error text is the last_error, the previous synced_at stays, there is no retry
        job, playlist_id = await self.make_job(["a"], synced_at="2026-12-15T10:00:00+00:00")
        self.downloader.outcomes = [outcome] * 5
        with self.assertLogs(WORKER_LOGGER, level="ERROR") as logs:
            await self.run_job(job)

        source = (await self.read_sources(playlist_id))[0]
        self.assertEqual(source["last_error"], error_text)
        self.assertEqual(source["synced_at"], "2026-12-15T10:00:00+00:00")
        self.assertGreater(datetime.fromisoformat(source["attempted_at"]), datetime.fromisoformat(source["synced_at"]))
        self.assertEqual(datetime.fromisoformat(source["attempted_at"]).utcoffset(), timedelta(0))
        self.assertEqual(len(self.downloader.calls), 1)
        self.assertIn(error_text, logs.output[0])
        self.assertEqual(await self.count_songs(), 0)

    async def test_permanent_error_fails_at_once(self) -> None:
        await self.check_fails_at_once("permanent", "permanent failure")

    async def test_authentication_error_fails_at_once(self) -> None:
        await self.check_fails_at_once("authentication", "sign-in needed")

    async def test_not_found_fails_at_once(self) -> None:
        await self.check_fails_at_once("not_found", "gone")

    async def test_unexpected_error_fails_and_is_logged_with_its_type(self) -> None:
        job, playlist_id = await self.make_job(["a"])
        self.downloader.outcomes = ["crash"]
        with self.assertLogs(WORKER_LOGGER, level="ERROR") as logs:
            await self.run_job(job)

        self.assertEqual((await self.read_sources(playlist_id))[0]["last_error"], "RuntimeError: boom")
        self.assertIn("RuntimeError: boom", logs.output[0])

    async def test_a_module_that_is_not_enabled_fails_the_source(self) -> None:
        job, playlist_id = await self.make_job(["a"])
        await self.set_setting("modules.fake_source.enabled", False)
        with self.assertLogs(WORKER_LOGGER, level="ERROR"):
            await self.run_job(job)

        self.assertIn("No enabled downloader module handles the type 'fake'", (await self.read_sources(playlist_id))[0]["last_error"])
        self.assertEqual(self.downloader.calls, [])

    async def test_temporary_errors_are_retried_until_it_works(self) -> None:
        job, playlist_id = await self.make_job(["a"], last_error="old error")
        self.downloader.outcomes = ["temporary", "temporary", "ok"]
        with self.assertLogs(WORKER_LOGGER, level="WARNING") as logs:
            await self.run_job(job)

        self.assertEqual(len(self.downloader.calls), 3)
        self.assertEqual(len(logs.output), 2)
        self.assertIn("retry 1", logs.output[0])
        self.assertIn("temporary failure", logs.output[0])
        self.assertIn("retry 2", logs.output[1])
        source = (await self.read_sources(playlist_id))[0]
        self.assertIsNone(source["last_error"])
        self.assertIsNotNone(source["synced_at"])

    async def test_three_retries_and_then_the_error_is_written(self) -> None:
        job, playlist_id = await self.make_job(["a"])
        self.downloader.outcomes = ["temporary"] * 4
        with self.assertLogs(WORKER_LOGGER, level="WARNING") as logs:
            await self.run_job(job)

        self.assertEqual(len(self.downloader.calls), 4)
        self.assertEqual(len(logs.output), 4)
        self.assertIn("failed after 3 retries: temporary failure", logs.output[3])
        source = (await self.read_sources(playlist_id))[0]
        self.assertEqual(source["last_error"], "temporary failure")
        self.assertIsNone(source["synced_at"])

    async def test_backoff_waits_the_delay_or_what_the_remote_asked(self) -> None:
        slept: list[float] = []

        async def record_sleep(delay: float) -> None:
            slept.append(delay)

        worker = SyncWorker(self.plain, self.registry, self.sync_queue, retry_delays=(1.0, 2.0, 3.0))
        job, _ = await self.make_job(["a"])
        self.downloader.outcomes = ["temporary", "temporary_after", "ok"]
        with mock.patch("ov_radio.workers.sync_worker.asyncio.sleep", new=record_sleep):
            with self.assertLogs(WORKER_LOGGER, level="WARNING"):
                await worker.run_job(job)

        # 1 s for the first retry; the second asked for 5 s, more than its 2 s
        self.assertEqual(slept, [1.0, 5.0])

    async def test_only_the_entry_of_the_source_is_written(self) -> None:
        first = make_source(["a"])
        second = make_source(["b"], last_error="other error", synced_at="2026-01-01T00:00:00+00:00")
        playlist_id = await self.make_playlist([first, second])
        await self.run_job(SyncJob(playlist_id=playlist_id, source=first, origin=SongOrigin.PLAYLIST_SYNC))

        sources = await self.read_sources(playlist_id)
        self.assertIsNotNone(sources[0]["synced_at"])
        self.assertEqual(sources[1], second)
        self.assertEqual(sources[0]["ref"], first["ref"])

    async def test_a_source_removed_while_it_synced_is_nothing_to_write(self) -> None:
        job, playlist_id = await self.make_job(["a"])

        async def remove_the_sources(source: dict[str, Any]) -> None:
            async with self.plain() as session:
                playlist = await session.get(Playlist, playlist_id)
                playlist.sources = []
                await session.commit()

        self.downloader.before_sync = remove_the_sources
        with self.assertLogs(WORKER_LOGGER, level="ERROR") as logs:
            await self.run_job(job)

        # The playlist lost the source: the rows cannot be applied (not found), and no entry is written back
        self.assertIn("Source", logs.output[0])
        self.assertEqual(await self.read_sources(playlist_id), [])

    async def test_a_playlist_deleted_while_it_synced_is_nothing_to_write(self) -> None:
        job, playlist_id = await self.make_job(["a"])

        async def delete_the_playlist(source: dict[str, Any]) -> None:
            async with self.plain() as session:
                playlist = await session.get(Playlist, playlist_id)
                await session.delete(playlist)
                await session.commit()

        self.downloader.before_sync = delete_the_playlist
        with self.assertLogs(WORKER_LOGGER, level="ERROR") as logs:
            await self.run_job(job)

        self.assertIn("Playlist", logs.output[0])
        async with self.plain() as session:
            self.assertIsNone(await session.get(Playlist, playlist_id))

    async def test_the_slots_are_the_concurrency_setting_and_no_more(self) -> None:
        await self.set_setting("downloader.concurrency", 2)
        probe = ConcurrencyProbe()
        self.downloader.before_sync = probe.hold
        for index in range(5):
            self.sync_queue.add(SyncJob(playlist_id=None, source=make_source([f"k{index}"]), origin=SongOrigin.SINGLE_DOWNLOAD))

        task = asyncio.create_task(self.worker.run())
        try:
            await asyncio.wait_for(self.sync_queue.queue.join(), WAIT_LIMIT)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        self.assertEqual(probe.maximum, 2)
        self.assertEqual(await self.count_songs(), 5)
        self.assertEqual(self.sync_queue.busy_keys, set())

    async def test_a_source_that_is_running_is_not_synced_a_second_time(self) -> None:
        release = asyncio.Event()
        started = asyncio.Event()

        async def block(source: dict[str, Any]) -> None:
            started.set()
            await release.wait()

        self.downloader.before_sync = block
        job, playlist_id = await self.make_job(["a"])
        self.sync_queue.add(job)
        task = asyncio.create_task(self.worker.run())
        try:
            await asyncio.wait_for(started.wait(), WAIT_LIMIT)
            with self.assertLogs(QUEUE_LOGGER, level="INFO") as logs:
                self.assertFalse(self.sync_queue.add(job))
            self.assertIn("already queued or running", logs.output[0])
            release.set()
            await asyncio.wait_for(self.sync_queue.queue.join(), WAIT_LIMIT)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)

        self.assertEqual(len(self.downloader.calls), 1)
        self.assertTrue(self.sync_queue.add(job))

    async def test_a_job_that_breaks_the_worker_does_not_kill_the_slot(self) -> None:
        first = SyncJob(playlist_id=None, source=make_source(["a"]), origin=SongOrigin.SINGLE_DOWNLOAD)
        second = SyncJob(playlist_id=None, source=make_source(["b"]), origin=SongOrigin.SINGLE_DOWNLOAD)
        real_run_job = self.worker.run_job
        calls: list[str] = []

        async def run_job(job: SyncJob) -> None:
            calls.append(job.source["ref"]["ids"][0])
            if len(calls) == 1:
                raise RuntimeError("worker bug")
            await real_run_job(job)

        await self.set_setting("downloader.concurrency", 1)
        self.sync_queue.add(first)
        self.sync_queue.add(second)
        with mock.patch.object(self.worker, "run_job", run_job):
            task = asyncio.create_task(self.worker.run())
            try:
                with self.assertLogs(WORKER_LOGGER, level="ERROR") as logs:
                    await asyncio.wait_for(self.sync_queue.queue.join(), WAIT_LIMIT)
            finally:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

        self.assertIn("broke", logs.output[0])
        self.assertEqual(calls, ["a", "b"])
        self.assertEqual(await self.count_songs(), 1)


class TestPlaylistSyncer(SyncCase):
    NOW = datetime(2026, 12, 16, 12, 0, tzinfo=UTC)

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()

        def read_clock() -> datetime:
            return self.NOW

        self.syncer = PlaylistSyncer(self.plain, self.sync_queue, read_clock)

    def drain_ids(self) -> list[str]:
        # Ids of the sources that were queued
        ids: list[str] = []
        while not self.sync_queue.queue.empty():
            ids.append(self.sync_queue.queue.get_nowait().source["id"])
        return ids

    async def test_a_source_that_was_never_synced_is_due(self) -> None:
        source = make_source(["a"], sync_interval_hours=6)
        await self.make_playlist([source])

        self.assertEqual(await self.syncer.queue_due_sources(), 1)
        self.assertEqual(self.drain_ids(), [source["id"]])

    async def test_due_means_synced_at_plus_the_interval_is_not_after_now(self) -> None:
        cases = {
            "long ago": ((self.NOW - timedelta(hours=7)).isoformat(), True),
            "just due": ((self.NOW - timedelta(hours=6)).isoformat(), True),
            "almost": ((self.NOW - timedelta(hours=6) + timedelta(seconds=1)).isoformat(), False),
            "recent": ((self.NOW - timedelta(minutes=30)).isoformat(), False),
            "naive is utc": ((self.NOW - timedelta(hours=7)).replace(tzinfo=None).isoformat(), True),
            "other zone": ((self.NOW - timedelta(hours=5)).astimezone(timezone_plus_two()).isoformat(), False),
        }
        for name, (synced_at, due) in cases.items():
            source = make_source(["a"], sync_interval_hours=6, synced_at=synced_at)
            self.assertEqual(self.syncer.is_due(source, self.NOW), due, name)

    async def test_a_source_without_interval_is_only_synced_by_hand(self) -> None:
        await self.make_playlist([make_source(["a"], sync_interval_hours=None)])

        self.assertEqual(await self.syncer.queue_due_sources(), 0)
        self.assertEqual(self.drain_ids(), [])

    async def test_only_the_due_sources_of_every_playlist_are_queued(self) -> None:
        due = make_source(["a"], sync_interval_hours=1, synced_at=(self.NOW - timedelta(hours=2)).isoformat())
        recent = make_source(["b"], sync_interval_hours=1, synced_at=(self.NOW - timedelta(minutes=5)).isoformat())
        other_due = make_source(["c"], sync_interval_hours=24)
        await self.make_playlist([due, recent])
        await self.make_playlist(None)
        await self.make_playlist([other_due])

        self.assertEqual(await self.syncer.queue_due_sources(), 2)
        self.assertEqual(self.drain_ids(), [due["id"], other_due["id"]])

    async def test_the_jobs_are_playlist_syncs_of_their_playlist(self) -> None:
        source = make_source(["a"], sync_interval_hours=1)
        playlist_id = await self.make_playlist([source])
        await self.syncer.queue_due_sources()
        job = self.sync_queue.queue.get_nowait()

        self.assertEqual((job.playlist_id, job.origin), (playlist_id, SongOrigin.PLAYLIST_SYNC))
        self.assertEqual(job.source, source)

    async def test_a_source_already_queued_or_running_is_skipped(self) -> None:
        source = make_source(["a"], sync_interval_hours=1)
        playlist_id = await self.make_playlist([source])
        self.sync_queue.add(SyncJob(playlist_id=playlist_id, source=source, origin=SongOrigin.PLAYLIST_SYNC))

        # Queued: skipped without a log line
        self.assertEqual(await self.syncer.queue_due_sources(), 0)
        self.assertEqual(self.sync_queue.queue.qsize(), 1)

        # Running: taken from the queue and not finished
        await self.sync_queue.get()
        self.assertEqual(await self.syncer.queue_due_sources(), 0)
        self.assertEqual(self.sync_queue.queue.qsize(), 0)

    async def test_a_failed_source_waits_its_interval_after_the_last_try(self) -> None:
        recent = (self.NOW - timedelta(minutes=10)).isoformat()
        source = make_source(["a"], sync_interval_hours=1, last_error="boom", attempted_at=recent)
        await self.make_playlist([source])
        self.assertEqual(await self.syncer.queue_due_sources(), 0)

        # Once the interval after the try has passed it is due again
        late = (self.NOW - timedelta(hours=1)).isoformat()
        self.assertTrue(self.syncer.is_due(make_source(["a"], sync_interval_hours=1, last_error="boom", attempted_at=late), self.NOW))

    async def test_the_last_try_counts_not_only_the_last_success(self) -> None:
        old = (self.NOW - timedelta(hours=30)).isoformat()
        recent = (self.NOW - timedelta(minutes=5)).isoformat()
        tried_lately = make_source(["a"], sync_interval_hours=6, synced_at=old, attempted_at=recent)
        synced_lately = make_source(["a"], sync_interval_hours=6, synced_at=recent, attempted_at=old)
        both_old = make_source(["a"], sync_interval_hours=6, synced_at=old, attempted_at=old)
        self.assertFalse(self.syncer.is_due(tried_lately, self.NOW))
        self.assertFalse(self.syncer.is_due(synced_lately, self.NOW))
        self.assertTrue(self.syncer.is_due(both_old, self.NOW))

    async def test_a_source_that_failed_before_attempted_at_existed_is_due(self) -> None:
        source = make_source(["a"], sync_interval_hours=1, last_error="boom")
        del source["attempted_at"]
        await self.make_playlist([source])

        self.assertEqual(await self.syncer.queue_due_sources(), 1)

    async def test_the_wait_is_read_again_every_round(self) -> None:
        sleeps: list[float] = []

        async def fake_sleep(delay: float) -> None:
            sleeps.append(delay)
            if len(sleeps) == 1:
                await self.set_setting("sync.check_minutes", 10)
            else:
                raise asyncio.CancelledError

        source = make_source(["a"], sync_interval_hours=1)
        await self.make_playlist([source])
        with mock.patch("ov_radio.workers.playlist_syncer.asyncio.sleep", new=fake_sleep):
            with self.assertRaises(asyncio.CancelledError):
                await self.syncer.run()

        # Five minutes by default, ten after the setting changed; the source was queued once
        self.assertEqual(sleeps, [300, 600])
        self.assertEqual(self.drain_ids(), [source["id"]])

    async def test_a_round_that_fails_is_logged_and_the_loop_goes_on(self) -> None:
        async def fake_sleep(delay: float) -> None:
            raise asyncio.CancelledError

        failing = mock.AsyncMock(side_effect=RuntimeError("database gone"))
        with mock.patch.object(self.syncer, "queue_due_sources", failing):
            with mock.patch("ov_radio.workers.playlist_syncer.asyncio.sleep", new=fake_sleep):
                with self.assertLogs(SYNCER_LOGGER, level="ERROR") as logs:
                    with self.assertRaises(asyncio.CancelledError):
                        await self.syncer.run()

        self.assertIn("database gone", logs.output[0])


def timezone_plus_two() -> timezone:
    # A zone that is not UTC, to check that the offset of synced_at counts
    return timezone(timedelta(hours=2))


class TestSyncApi(SyncCase):
    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()

        # The real app over the scratch database; the lifespan (workers) does not run
        app = create_app()

        async def override_session():
            async with self.tracked() as session:
                yield session

        app.dependency_overrides[get_session] = override_session
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        self.addAsyncCleanup(self.client.aclose)
        await log_in_as_admin(self.client, self.plain)

        # The queue of the test instead of the process-wide one
        for target in (
            "ov_radio.controllers.http.download_controller.get_sync_queue",
            "ov_radio.controllers.http.playlist_controller.get_sync_queue",
        ):
            patcher = mock.patch(target, return_value=self.sync_queue)
            patcher.start()
            self.addCleanup(patcher.stop)

    def take_jobs(self) -> list[SyncJob]:
        jobs: list[SyncJob] = []
        while not self.sync_queue.queue.empty():
            jobs.append(self.sync_queue.queue.get_nowait())
        return jobs

    async def post_add(self, body: dict[str, Any]) -> httpx.Response:
        return await self.client.post("/downloads/add", json=body)

    async def test_add_with_a_ref_queues_a_single_download(self) -> None:
        response = await self.post_add({"type": "fake", "ref": {"ids": ["a"]}})

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"queued": True})
        jobs = self.take_jobs()
        self.assertEqual(len(jobs), 1)
        self.assertEqual((jobs[0].playlist_id, jobs[0].origin), (None, SongOrigin.SINGLE_DOWNLOAD))
        source = jobs[0].source
        self.assertEqual((source["type"], source["ref"]), ("fake", {"ids": ["a"]}))
        self.assertEqual(source["options"], {"quality": "high", "limit": 5})
        self.assertEqual((source["sync_deletes"], source["sync_interval_hours"], source["synced_at"], source["last_error"]), (False, None, None, None))
        self.assertEqual(await self.count_songs(), 0)

    async def test_add_with_a_text_goes_through_the_parse_of_the_downloader(self) -> None:
        response = await self.post_add({"type": "fake", "text": "fake:zzz"})

        self.assertEqual(response.status_code, 202)
        self.assertEqual(self.take_jobs()[0].source["ref"], {"ids": ["zzz"]})

    async def test_a_text_that_is_not_a_reference_is_422(self) -> None:
        response = await self.post_add({"type": "fake", "text": "nonsense"})

        self.assertEqual(response.status_code, 422)
        self.assertEqual(response.json()["detail"], "not a valid fake reference")
        self.assertEqual(self.take_jobs(), [])

    async def test_unknown_type_is_422(self) -> None:
        for body in ({"type": "nothing", "ref": {"ids": ["a"]}}, {"type": "nothing", "text": "fake:a"}):
            response = await self.post_add(body)
            self.assertEqual(response.status_code, 422, body)
            self.assertIn("'nothing'", response.json()["detail"])
        self.assertEqual(self.take_jobs(), [])

    async def test_disabled_module_is_422(self) -> None:
        await self.set_setting("modules.fake_source.enabled", False)
        response = await self.post_add({"type": "fake", "ref": {"ids": ["a"]}})

        self.assertEqual(response.status_code, 422)
        self.assertIn("'fake'", response.json()["detail"])
        self.assertEqual(self.take_jobs(), [])

    async def test_ref_and_text_together_or_none_are_422(self) -> None:
        for body in ({"type": "fake", "ref": {"ids": ["a"]}, "text": "fake:a"}, {"type": "fake"}, {"ref": {"ids": ["a"]}}):
            response = await self.post_add(body)
            self.assertEqual(response.status_code, 422, body)
        self.assertEqual(self.take_jobs(), [])

    async def test_the_same_single_download_twice_is_queued_once(self) -> None:
        await self.post_add({"type": "fake", "ref": {"ids": ["a"]}})
        with self.assertLogs(QUEUE_LOGGER, level="INFO"):
            response = await self.post_add({"type": "fake", "ref": {"ids": ["a"]}})

        self.assertEqual(response.status_code, 202)
        self.assertEqual(len(self.take_jobs()), 1)

    async def test_types_with_their_options(self) -> None:
        response = await self.client.request("QUERY", "/downloads/types")

        self.assertEqual(response.status_code, 200)
        types = response.json()
        self.assertEqual(len(types), 1)
        self.assertEqual((types[0]["type"], types[0]["module"]), ("fake", "fake_source"))
        options: dict[str, Any] = {}
        for option in types[0]["options"]:
            options[option["key"]] = option
        self.assertEqual(options["quality"]["choices"], ["low", "high"])
        self.assertEqual(options["quality"]["default"], "high")
        self.assertEqual((options["limit"]["type"], options["limit"]["minimum"], options["limit"]["maximum"]), ("int", 1, 10))

        await self.set_setting("modules.fake_source.enabled", False)
        response = await self.client.request("QUERY", "/downloads/types")
        self.assertEqual(response.json(), [])

    async def test_modules_list_shows_the_capabilities(self) -> None:
        response = await self.client.request("QUERY", "/modules/list", json={})

        modules: dict[str, Any] = {}
        for module in response.json():
            modules[module["name"]] = module
        self.assertEqual(modules["fake_source"]["capabilities"], [{"kind": "downloader", "name": "fake"}])
        self.assertNotIn("type", modules["fake_source"])

    async def test_sync_queues_every_source_of_the_playlist(self) -> None:
        first = make_source(["a"])
        second = make_source(["b"])
        playlist_id = await self.make_playlist([first, second])
        response = await self.client.post("/playlists/sync", json={"id": playlist_id})

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"queued": 2})
        jobs = self.take_jobs()
        self.assertEqual([jobs[0].source["id"], jobs[1].source["id"]], [first["id"], second["id"]])
        self.assertEqual((jobs[0].playlist_id, jobs[0].origin), (playlist_id, SongOrigin.PLAYLIST_SYNC))

    async def test_sync_of_one_source(self) -> None:
        first = make_source(["a"])
        second = make_source(["b"])
        playlist_id = await self.make_playlist([first, second])
        response = await self.client.post("/playlists/sync", json={"id": playlist_id, "source_id": second["id"]})

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"queued": 1})
        self.assertEqual(self.take_jobs()[0].source["id"], second["id"])

    async def test_sync_does_not_queue_what_is_already_queued(self) -> None:
        playlist_id = await self.make_playlist([make_source(["a"])])
        await self.client.post("/playlists/sync", json={"id": playlist_id})
        with self.assertLogs(QUEUE_LOGGER, level="INFO"):
            response = await self.client.post("/playlists/sync", json={"id": playlist_id})

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"queued": 0})
        self.assertEqual(len(self.take_jobs()), 1)

    async def test_sync_of_something_that_does_not_exist_is_404(self) -> None:
        playlist_id = await self.make_playlist([make_source(["a"])])

        self.assertEqual((await self.client.post("/playlists/sync", json={"id": 9999})).status_code, 404)
        response = await self.client.post("/playlists/sync", json={"id": playlist_id, "source_id": "nope"})
        self.assertEqual(response.status_code, 404)
        self.assertEqual(self.take_jobs(), [])

    async def test_sync_of_a_playlist_without_sources_queues_nothing(self) -> None:
        playlist_id = await self.make_playlist(None)
        response = await self.client.post("/playlists/sync", json={"id": playlist_id})

        self.assertEqual(response.status_code, 202)
        self.assertEqual(response.json(), {"queued": 0})

    async def test_saving_a_playlist_validates_its_sources(self) -> None:
        body = [{"user_id": self.user_id, "name": "list", "public": False, "sources": [{"type": "fake", "ref": {"ids": ["a"]}, "synced_at": "2030-01-01T00:00:00+00:00"}]}]
        response = await self.client.post("/playlists/save", json=body)

        self.assertEqual(response.status_code, 200)
        source = response.json()[0]["sources"][0]
        self.assertEqual(source["options"], {"quality": "high", "limit": 5})
        self.assertIsNone(source["synced_at"])
        self.assertNotIn("synced_at", response.json()[0].keys())
        self.assertNotIn("sync_interval_hours", response.json()[0].keys())

        body[0]["sources"][0]["type"] = "nothing"
        response = await self.client.post("/playlists/save", json=body)
        self.assertEqual(response.status_code, 422)
        body[0]["sources"][0]["type"] = "fake"
        body[0]["sources"][0]["options"] = {"quality": "medium"}
        response = await self.client.post("/playlists/save", json=body)
        self.assertEqual(response.status_code, 422)


class TestSyncToPlaced(SyncCase):
    async def create_artist_and_album(self, song_id: int) -> None:
        # What the tagger will do later: the song gets a primary artist and album, the placement needs them
        async with self.tracked() as session:
            artist = Artist(name="Artist")
            session.add(artist)
            await session.flush()
            album = Album(name="Album", artist_id=artist.id)
            session.add(album)
            await session.flush()
            session.add(AlbumSong(song_id=song_id, album_id=album.id, disc=1, track=1, is_primary=True))
            session.add(ArtistSong(song_id=song_id, artist_id=artist.id, sort=0, is_primary=True))
            await session.commit()

    async def test_a_synced_song_is_pending_and_then_placed(self) -> None:
        source = make_source(["a"])
        playlist_id = await self.make_playlist([source])
        await self.run_job(SyncJob(playlist_id=playlist_id, source=source, origin=SongOrigin.PLAYLIST_SYNC))
        song_id = (await self.read_rows(playlist_id))[0][0]

        # Born pending with its file in temp, no downloading state in between; the work folder is clean
        song = await self.load_song(song_id)
        self.assertEqual(song.file_status, FileStatus.PENDING)
        self.assertTrue(song.file.startswith("temp://"))
        self.assertEqual(self.change_queue.drain(), {("Song", song_id)})
        self.assertEqual(list((self.work_dir / "fake").iterdir()), [])

        # The placement worker takes it as it takes an upload
        placement = FilePlacementWorker(self.plain, self.service, "local", self.change_queue, FakeOpusTags())
        await self.create_artist_and_album(song_id)
        await placement.process(self.change_queue.drain())
        song = await self.load_song(song_id)
        key = "Artist (1)/Album (1)/music/files/01 - Title a (1).opus"
        self.assertEqual(song.file_status, FileStatus.PLACED)
        self.assertEqual(song.file, f"local://{key}")
        self.assertEqual(song.size, len(FILE_CONTENT) + len(TAGS_MARK))
        self.assertTrue(await self.local.exists(key))
        self.assertEqual(await self.list_keys(self.staging), [])

    async def test_a_second_sync_of_the_same_source_adds_nothing(self) -> None:
        source = make_source(["a", "b"])
        playlist_id = await self.make_playlist([source])
        job = SyncJob(playlist_id=playlist_id, source=source, origin=SongOrigin.PLAYLIST_SYNC)
        await self.run_job(job)
        await self.run_job(job)

        self.assertEqual(await self.count_songs(), 2)
        self.assertEqual(len(await self.read_rows(playlist_id)), 2)
        self.assertEqual(len(await self.list_keys(self.staging)), 2)


if __name__ == "__main__":
    unittest.main()
