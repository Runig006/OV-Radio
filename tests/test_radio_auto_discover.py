import ov_radio.testing.test_environment  # noqa: F401

from unittest.mock import AsyncMock, patch

from ov_radio.controllers.http.library.radio_controller import RadioController
from ov_radio.database import session_factory
from ov_radio.models.base import utc_now
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.user import Permission, User
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.testing.catalog_samples import create_song, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.radios.radio_auto_discover import RadioAutoDiscover, get_radio_auto_discover
from ov_radio.workers.radios.radio_player import get_radio_player

AUTO_LOGGER = "ov_radio.workers.radios.radio_auto_discover"
SONG_DURATION = 100
FILE_SIZE = 4000


class FakeSuggestModule(Module):
    async def suggest_songs(self, seed_ids: list[int], limit: int, context: ModuleContext) -> list[SongHint]:
        return []


class TestRadioAutoDiscover(DatabaseTestCase):
    # The automatic discover looks at the songs ahead of the one that is on and queues a discover by itself when they are few

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.register_settings()
        await get_module_registry().start_module(self.add_module("suggester", FakeSuggestModule()))
        get_radio_player.cache_clear()
        self.addCleanup(get_radio_player.cache_clear)
        self.player = get_radio_player()
        self.addCleanup(self.player.cancel_timers)
        async with session_factory() as session:
            owner = User(name="owner", password="test", permissions=[Permission.LIBRARY_VIEW.value, Permission.LIBRARY_ADD.value])
            account_owner = User(name="account owner", password="test")
            session.add_all([owner, account_owner])
            await session.commit()
            self.owner_id = owner.id
            self.account_user_id = account_owner.id
            radio = {
                "name": "Mix",
                "users": [{"user_id": owner.id, "can_edit": True}],
            }
            self.radio_id = (await RadioService(session).save([radio]))[0].id
        self.song_ids = {}

    # region Helpers

    async def add_songs(self, count: int, origin: int = RadioSongOrigin.HAND, prefix: str = "Song") -> list[int]:
        # Playable songs at the end of the queue, named after their place
        song_ids = []
        start = len(self.song_ids)
        for number in range(start, start + count):
            title = f"{prefix} {number}"
            song_id = await create_song(title)
            values = {
                "duration": SONG_DURATION,
                "size": FILE_SIZE,
                "file": f"local://{number}.opus",
            }
            await save_song_values(song_id, values)
            self.song_ids[title] = song_id
            song_ids.append(song_id)
        async with session_factory() as session:
            await RadioService(session).add_songs(self.radio_id, song_ids, origin)
        return song_ids

    async def enable(self, below: int = 3, count: int = 5, user_id: int | None = None) -> None:
        item = {
            "id": self.radio_id,
            "auto_discover": True,
            "auto_discover_below": below,
            "auto_discover_count": count,
            "auto_discover_user_id": user_id,
        }
        async with session_factory() as session:
            await RadioService(session).save([item])

    async def mark(self, song_id: int) -> None:
        async with session_factory() as session:
            await RadioService(session).move_marker(self.radio_id, song_id)

    async def check(self) -> None:
        async with session_factory() as session:
            await get_radio_auto_discover().check_radio(session, self.radio_id)

    async def list_works(self) -> list[Work]:
        async with session_factory() as session:
            return await WorkService(session).find_works_by_radio_ids([self.radio_id])

    def build_caller(self) -> User:
        permissions = [Permission.LIBRARY_VIEW.value, Permission.LIBRARY_ADD.value]
        return User(id=self.owner_id, name="owner", password="test", permissions=permissions)

    # endregion

    # region The check

    async def test_a_radio_with_the_automatic_discover_off_queues_nothing(self) -> None:
        await self.add_songs(2)

        await self.check()

        self.assertEqual(await self.list_works(), [])

    async def test_with_as_many_songs_ahead_as_the_limit_or_more_nothing_is_queued(self) -> None:
        song_ids = await self.add_songs(4)
        await self.enable(below=3)
        await self.mark(song_ids[0])

        await self.check()

        self.assertEqual(await self.list_works(), [])

    async def test_with_fewer_songs_ahead_than_the_limit_one_suggest_is_queued_with_the_target_and_the_account(self) -> None:
        song_ids = await self.add_songs(4)
        await self.add_songs(2, RadioSongOrigin.DISCOVERED, "Found")
        await self.enable(below=3, count=7, user_id=self.account_user_id)
        await self.mark(song_ids[3])

        await self.check()

        works = await self.list_works()
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].type, WorkType.SUGGEST)
        expected_payload = {
            "radio_id": self.radio_id,
            "target": 9,
            "module": "suggester",
            "account_user_id": self.account_user_id,
        }
        self.assertEqual(works[0].payload, expected_payload)
        self.assertEqual(works[0].user_id, self.account_user_id)
        self.assertEqual(works[0].radio_id, self.radio_id)

    async def test_without_a_user_of_the_account_the_work_asks_with_the_accounts_of_the_server(self) -> None:
        await self.add_songs(1)
        await self.enable(user_id=None)

        await self.check()

        works = await self.list_works()
        self.assertEqual(len(works), 1)
        self.assertIsNone(works[0].payload["account_user_id"])
        self.assertIsNone(works[0].user_id)

    async def test_while_a_discover_waits_or_runs_no_second_one_is_queued(self) -> None:
        await self.add_songs(1)
        await self.enable()

        await self.check()
        await self.check()
        self.assertEqual(len(await self.list_works()), 1)

        async with session_factory() as session:
            await WorkService(session).delete([(await self.list_works())[0].id])
            item = {
                "type": WorkType.FIND_SONG,
                "radio_id": self.radio_id,
                "payload": {"radio_id": self.radio_id, "target": 5},
                "run_at": utc_now(),
            }
            await WorkService(session).save([item])
        await self.check()
        works = await self.list_works()
        self.assertEqual(len(works), 1)
        self.assertEqual(works[0].type, WorkType.FIND_SONG)

    async def test_without_songs_of_its_own_nothing_is_queued_and_nothing_is_raised(self) -> None:
        await self.add_songs(1, RadioSongOrigin.DISCOVERED, "Found")
        await self.enable()

        with self.assertLogs(AUTO_LOGGER, level="INFO") as logs:
            await self.check()

        self.assertEqual(await self.list_works(), [])
        self.assertIn("no songs of its own", logs.output[0])

    async def test_without_a_running_module_that_suggests_nothing_is_queued_and_nothing_is_raised(self) -> None:
        await self.add_songs(1)
        await self.enable()
        await get_module_registry().stop_module(get_module_registry().modules_by_name["suggester"])

        with self.assertLogs(AUTO_LOGGER, level="INFO") as logs:
            await self.check()

        self.assertEqual(await self.list_works(), [])
        self.assertIn("suggester is not a running module that suggests songs", logs.output[0])

    async def test_any_other_failure_is_logged_and_never_raised(self) -> None:
        await self.add_songs(1)
        await self.enable()

        with patch.object(RadioAutoDiscover, "queue_when_short", AsyncMock(side_effect=RuntimeError("The database is gone"))):
            with self.assertLogs(AUTO_LOGGER, level="ERROR") as logs:
                await self.check()

        self.assertIn("The automatic discover of the radio", logs.output[0])
        self.assertIn("The database is gone", logs.output[0])

    async def test_a_radio_that_does_not_exist_is_left_alone(self) -> None:
        async with session_factory() as session:
            await get_radio_auto_discover().check_radio(session, self.radio_id + 100)

        self.assertEqual(await self.list_works(), [])

    async def test_without_a_marked_entry_the_whole_queue_counts_as_ahead(self) -> None:
        await self.add_songs(3)
        await self.enable(below=3)

        await self.check()
        self.assertEqual(await self.list_works(), [])

        await self.enable(below=4)
        await self.check()
        self.assertEqual(len(await self.list_works()), 1)

    async def test_the_songs_deleted_do_not_count_as_ahead(self) -> None:
        song_ids = await self.add_songs(4)
        await self.enable(below=3)
        await self.mark(song_ids[0])
        await self.check()
        self.assertEqual(await self.list_works(), [])

        async with session_factory() as session:
            await SongService(session).delete([song_ids[2]], trash=True)
        await self.check()

        self.assertEqual(len(await self.list_works()), 1)

    # endregion

    # region The callers

    async def test_the_player_moving_to_the_next_song_queues_the_discover_when_few_are_ahead(self) -> None:
        song_ids = await self.add_songs(4)
        await self.enable(below=3)
        async with session_factory() as session:
            await self.player.play(session, self.radio_id, song_ids[0])
        self.assertEqual(await self.list_works(), [])

        async with session_factory() as session:
            answer = await self.player.play_next(session, self.radio_id)

        self.assertEqual(answer["song_id"], song_ids[1])
        self.assertEqual(len(await self.list_works()), 1)

    async def test_the_player_moving_with_many_ahead_queues_nothing(self) -> None:
        song_ids = await self.add_songs(6)
        await self.enable(below=3)
        async with session_factory() as session:
            await self.player.play(session, self.radio_id, song_ids[0])
            await self.player.play_next(session, self.radio_id)

        self.assertEqual(await self.list_works(), [])

    async def test_the_end_of_a_song_queues_the_discover_when_few_are_ahead(self) -> None:
        song_ids = await self.add_songs(3)
        await self.enable(below=3)
        async with session_factory() as session:
            await self.player.play(session, self.radio_id, song_ids[0])
        self.assertEqual(await self.list_works(), [])
        self.player.timers.pop(self.radio_id).cancel()

        await self.player.end_song(self.radio_id, song_ids[0])

        self.assertEqual(self.player.states[self.radio_id]["song_id"], song_ids[1])
        self.assertEqual(len(await self.list_works()), 1)

    async def test_a_failure_of_the_check_does_not_break_the_playback(self) -> None:
        song_ids = await self.add_songs(3)
        await self.enable(below=3)
        async with session_factory() as session:
            await self.player.play(session, self.radio_id, song_ids[0])

        with patch.object(RadioAutoDiscover, "queue_when_short", AsyncMock(side_effect=RuntimeError("It broke"))):
            with self.assertLogs(AUTO_LOGGER, level="ERROR"):
                async with session_factory() as session:
                    answer = await self.player.play_next(session, self.radio_id)

        self.assertEqual(answer["song_id"], song_ids[1])
        self.assertFalse(answer["is_paused"])
        async with session_factory() as session:
            current = await RadioService(session).find_current_entries([self.radio_id])
        self.assertEqual(current[self.radio_id][0], song_ids[1])

    async def test_removing_songs_from_the_queue_looks_whether_it_is_short(self) -> None:
        song_ids = await self.add_songs(5)
        await self.enable(below=3)
        await self.mark(song_ids[0])
        async with session_factory() as session:
            answer = await RadioController().remove_songs(
                radio_id=self.radio_id,
                song_ids=[song_ids[4]],
                session=session,
                user=self.build_caller(),
            )
        self.assertEqual(answer, {"removed": 1})
        self.assertEqual(await self.list_works(), [])

        async with session_factory() as session:
            await RadioController().remove_songs(
                radio_id=self.radio_id,
                song_ids=[song_ids[2]],
                session=session,
                user=self.build_caller(),
            )

        self.assertEqual(len(await self.list_works()), 1)

    async def test_adding_songs_does_not_look_at_it(self) -> None:
        await self.add_songs(1)
        await self.enable()
        async with session_factory() as session:
            await RadioController().add_songs(
                radio_id=self.radio_id,
                song_ids=[await create_song("By hand")],
                session=session,
                user=self.build_caller(),
            )

        self.assertEqual(await self.list_works(), [])

    # endregion
