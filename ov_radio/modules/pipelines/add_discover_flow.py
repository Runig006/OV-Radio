import logging
from typing import Any

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.song import FileStatus, InfoStatus, SongOrigin
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.pipelines.child_works import ChildWorks
from ov_radio.modules.pipelines.results.add_discover_result import AddDiscoverResult
from ov_radio.modules.pipelines.results.find_result import FindResult
from ov_radio.modules.pipelines.results.import_result import ImportResult
from ov_radio.modules.pipelines.results.suggest_result import SuggestResult
from ov_radio.modules.pipelines.suggest_flow import drop_repeated_songs
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.song_finder import find_source_songs, is_here
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService

logger = logging.getLogger(__name__)

# Songs of the queue, at most, that the suggestions start from
SEED_LIMIT = 5

# Songs a module is asked for, at most
SUGGEST_LIMIT = 50

# Songs looked for per song the discover adds, at most: the ones nobody finds leave room for the next ones
FIND_FACTOR = 2

# The steps of a discover after it asked for its suggestions: find them, put the found ones in the queue, end. While the
# discover is at the queue step the radio shows the songs it looks for
FIND_STEP = "find"
QUEUE_STEP = "queue"
END_STEP = "end"


class AddDiscoverFlow:
    # Adds count songs the radio would like to the end of its queue. The module of the work suggests songs after some
    # songs of the queue, the seeds, and each one the queue does not have is looked for, in the library first, then
    # through the finders. The first ones found go to the queue as discovered, in the order of the suggestions: a song
    # of the library as it is, one found elsewhere as a new song, REQUESTED and named as its finder believes it is; the
    # ones not here are imported then. A found song whose external ids no download module declares is imported from its
    # source instead, and goes to the queue when it is there. A new song no playlist has is temporary: it expires in
    # radios.song_hours. A radio deleted meanwhile ends it with what it did. payload: radio_id, count, module and
    # account_user_id, whose own accounts the suggest and the finds get

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry) -> None:
        self.session_factory = session_factory
        self.registry = registry

    async def add_discover(self, work: Work) -> ChildWorks | AddDiscoverResult:
        step = work.payload.get("step")
        radio_id = work.payload["radio_id"]
        async with self.session_factory() as session:
            radios = await RadioService(session).find_plain_by_ids([radio_id])
            children = await WorkService(session).find_child_works([work.id])
            await session.commit()
        if not radios:
            logger.info("Radio %s does not exist any more: its discover ends", radio_id)
            return AddDiscoverResult(song_ids=list(work.payload.get("song_ids") or []))
        if step is None:
            return await self.start_suggest(work)
        if step == FIND_STEP:
            return await self.start_finds(work, children)
        if step == QUEUE_STEP:
            return await self.queue_found_songs(work, children)
        return await self.end_discover(work, children)

    # region Suggest and find

    async def start_suggest(self, work: Work) -> ChildWorks:
        # The module does not know the queue: it is asked for as many more as the queue has, which may all come repeated
        radio_id = work.payload["radio_id"]
        async with self.session_factory() as session:
            radio_service = RadioService(session)
            seeds = await radio_service.find_seed_songs(radio_id, SEED_LIMIT)
            queue_keys = await radio_service.find_queue_keys(radio_id)
            await session.commit()
        if not seeds:
            raise PermanentError(f"Radio {radio_id} has no songs of its own to discover from")
        child = {
            "key": "suggest",
            "type": WorkType.SUGGEST,
            "payload": {
                "module": work.payload["module"],
                "seed_ids": [seed.id for seed in seeds],
                "limit": min(work.payload["count"] + len(queue_keys), SUGGEST_LIMIT),
                "account_user_id": work.payload["account_user_id"],
            },
        }
        payload = dict(work.payload)
        payload["step"] = FIND_STEP
        return ChildWorks(payload=payload, works=[child])

    async def start_finds(self, work: Work, children: list[Work]) -> ChildWorks | AddDiscoverResult:
        # One find per suggested song the queue does not have, in the order of the suggestions
        suggested = self.find_child(children, "suggest")
        if suggested.last_error is not None:
            raise PermanentError(suggested.last_error)
        async with self.session_factory() as session:
            queue_keys = await RadioService(session).find_queue_keys(work.payload["radio_id"])
            await session.commit()
        hints = drop_repeated_songs(SuggestResult.from_payload(suggested.result).hints, queue_keys)
        finds = []
        for hint in hints[:FIND_FACTOR * work.payload["count"]]:
            child = {
                "key": f"find_{len(finds)}",
                "type": WorkType.FIND_SONG,
                "payload": {
                    "wanted": hint.to_payload(),
                    "account_user_id": work.payload["account_user_id"],
                },
            }
            finds.append(child)
        if not finds:
            logger.info("Radio %s discover: no song to find", work.payload["radio_id"])
            return AddDiscoverResult(song_ids=[])
        payload = dict(work.payload)
        payload["step"] = QUEUE_STEP
        return ChildWorks(payload=payload, works=finds)

    def find_child(self, children: list[Work], key: str) -> Work:
        for child in children:
            if child.key == key:
                return child
        raise LookupError(f"The discover has no child {key}")

    # endregion

    # region Queue

    async def queue_found_songs(self, work: Work, children: list[Work]) -> ChildWorks | AddDiscoverResult:
        # The first count songs found, in the order of the suggestions, go to the queue now; the ones not here are
        # imported and the ones only a source brings are imported from it
        found_results = self.list_found_results(work, children)
        song_ids = await self.save_found_songs(found_results)
        source_founds = []
        for found_result in found_results:
            if found_result.song_id is None and found_result.found is not None:
                if not self.is_downloadable_song(found_result.found):
                    source_founds.append(found_result.found)
        async with self.session_factory() as session:
            await RadioService(session).add_songs(work.payload["radio_id"], song_ids, RadioSongOrigin.DISCOVERED, None,
                                                  work.created_at)
            imported_ids = await self.find_songs_to_import(SongService(session), song_ids)
        imports = self.build_imports(work, imported_ids, source_founds)
        payload = dict(work.payload)
        payload["song_ids"] = song_ids
        if not imports:
            return AddDiscoverResult(song_ids=song_ids)
        payload["step"] = END_STEP
        return ChildWorks(payload=payload, works=imports)

    def list_found_results(self, work: Work, children: list[Work]) -> list[FindResult]:
        # The finds that found the song, in the order of the suggestions, count of them at most
        found_results = []
        for child in children:
            if len(found_results) >= work.payload["count"]:
                break
            if child.type != WorkType.FIND_SONG or child.result is None:
                continue
            found_result = FindResult.from_payload(child.result)
            if found_result.song_id is not None or found_result.found is not None:
                found_results.append(found_result)
        return found_results

    def is_downloadable_song(self, found: FoundSource) -> bool:
        # A song found elsewhere becomes a song of its own when a running module downloads songs by one of its external
        # ids
        modules = self.registry.get_running_modules_with(ModuleCapability.DOWNLOAD_SONG)
        return self.registry.has_declared_external_id(found.hint.external_ids, modules)

    async def save_found_songs(self, found_results: list[FindResult]) -> list[int]:
        # The songs of the library as they are, and a new song for each one found elsewhere that a module downloads by
        # its external ids. A song another flow saved meanwhile with one of those ids is that one, unless it is in the
        # trash: it is looked for first, and a save that loses the race fails the step, which finds it when it runs
        # again
        founds = []
        for found_result in found_results:
            if found_result.song_id is None and self.is_downloadable_song(found_result.found):
                founds.append(found_result.found)
        async with self.session_factory() as session:
            existing_songs = await find_source_songs(session, founds)
            await session.commit()
            items = []
            for index, found in enumerate(founds):
                if existing_songs[index] is None:
                    items.append(self.build_found_song_item(found))
            saved_songs = []
            if items:
                saved_songs = await SongService(session).save(items)
        found_song_ids = []
        saved_index = 0
        for existing_song in existing_songs:
            if existing_song is None:
                found_song_ids.append(saved_songs[saved_index].id)
                saved_index += 1
            elif existing_song.deleted_at is None:
                found_song_ids.append(existing_song.id)
            else:
                found_song_ids.append(None)
        song_ids = []
        found_index = 0
        for found_result in found_results:
            if found_result.song_id is not None:
                song_ids.append(found_result.song_id)
                continue
            if not self.is_downloadable_song(found_result.found):
                continue
            if found_song_ids[found_index] is not None:
                song_ids.append(found_song_ids[found_index])
            found_index += 1
        return song_ids

    def build_found_song_item(self, found: FoundSource) -> dict[str, Any]:
        external_ids = []
        for external_id in found.hint.external_ids:
            item = {
                "provider": external_id.provider,
                "key_type": external_id.key_type,
                "external_id": external_id.external_id,
                "source": external_id.source,
            }
            external_ids.append(item)
        return {
            "title": found.hint.title,
            "variant": found.hint.variant,
            "origin": SongOrigin.SINGLE_DOWNLOAD,
            "file_status": FileStatus.REQUESTED,
            "info_status": InfoStatus.PENDING,
            "info_hint": found.hint.to_info_hint(),
            "external_ids": external_ids,
        }

    async def find_songs_to_import(self, song_service: SongService, song_ids: list[int]) -> list[int]:
        # The songs of the queue whose file is not there nor on its way, the new ones and the ones whose download
        # failed, and the ones asked for that no download has started yet
        imported_ids = []
        for song in await song_service.find_by_ids(song_ids):
            if not is_here(song) or song.file_status == FileStatus.REQUESTED:
                imported_ids.append(song.id)
        return imported_ids

    def build_imports(self, work: Work, imported_ids: list[int],
                      source_founds: list[FoundSource]) -> list[dict[str, Any]]:
        imports = []
        if imported_ids:
            child = {
                "key": "import",
                "type": WorkType.IMPORT,
                "payload": {
                    "song_ids": imported_ids,
                    "account_user_id": work.payload["account_user_id"],
                },
            }
            imports.append(child)
        for found in source_founds:
            child = {
                "key": f"import_source_{len(imports)}",
                "type": WorkType.IMPORT,
                "payload": {
                    "source": found.source,
                    "origin": SongOrigin.SINGLE_DOWNLOAD,
                    "hint": found.hint.to_payload(),
                    "account_user_id": work.payload["account_user_id"],
                },
            }
            imports.append(child)
        return imports

    async def end_discover(self, work: Work, children: list[Work]) -> AddDiscoverResult:
        # The songs imported from their sources go to the queue now, as they are then, up to count songs in all
        song_ids = list(work.payload["song_ids"])
        imported_songs = []
        for child in children:
            if child.type != WorkType.IMPORT or child.payload.get("source") is None or child.result is None:
                continue
            imported_songs.extend(ImportResult.from_payload(child.result).songs)
        async with self.session_factory() as session:
            source_song_ids = []
            for song_id in await SongService(session).find_current_song_ids(imported_songs):
                if len(song_ids) + len(source_song_ids) < work.payload["count"]:
                    source_song_ids.append(song_id)
            if source_song_ids:
                await RadioService(session).add_songs(work.payload["radio_id"], source_song_ids,
                                                      RadioSongOrigin.DISCOVERED, None, work.created_at)
        return AddDiscoverResult(song_ids=song_ids + source_song_ids)

    # endregion
