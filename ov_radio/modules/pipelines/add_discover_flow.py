import logging
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.song import CATALOG_FILE_STATUSES, FileStatus, InfoStatus, SongOrigin
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.pipelines.child_works import ChildWorks
from ov_radio.modules.pipelines.payloads.add_discover_payload import AddDiscoverPayload
from ov_radio.modules.pipelines.payloads.find_payload import FindPayload
from ov_radio.modules.pipelines.payloads.import_songs_payload import ImportSongsPayload
from ov_radio.modules.pipelines.payloads.import_source_payload import ImportSourcePayload
from ov_radio.modules.pipelines.payloads.suggest_payload import SuggestPayload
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
# discover is at the queue step the radio shows the songs it looks for, and at the end step the ones it imports
FIND_STEP = "find"
QUEUE_STEP = "queue"
END_STEP = "end"

# The statuses of an imported song whose file is there: in the catalog, or staged in temp and waiting to be placed
IMPORTED_FILE_STATUSES = (*CATALOG_FILE_STATUSES, FileStatus.PENDING)


class AddDiscoverFlow:
    # Adds count songs the radio would like to the end of its queue. The module of the work suggests songs after some
    # songs of the queue, the seeds, and each one the queue does not have is looked for, in the library first, then
    # through the finders. The first ones found, in the order of the suggestions, become songs: one of the library as
    # it is, one found elsewhere a new song, REQUESTED and named as its finder believes it is (finds that share an
    # external id are one new song). The ones that are here or on their way, with a download or an import open, go to
    # the queue as discovered at once; the ones not here are imported and go to the queue when their file is there. A
    # found song whose external ids no download module declares is imported from its source instead, and goes to the
    # queue when it is there. A new song no playlist has is temporary: it expires in radios.song_hours from when it
    # goes to the queue. A radio deleted meanwhile ends it with what it did. payload: AddDiscoverPayload

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry) -> None:
        self.session_factory = session_factory
        self.registry = registry

    async def add_discover(self, work: Work) -> ChildWorks | AddDiscoverResult:
        payload = AddDiscoverPayload.from_payload(work.payload)
        async with self.session_factory() as session:
            radios = await RadioService(session).find_plain_by_ids([payload.radio_id])
            children = await WorkService(session).find_child_works([work.id])
            await session.commit()
        if not radios:
            logger.info("Radio %s does not exist any more: its discover ends", payload.radio_id)
            return AddDiscoverResult(song_ids=list(payload.song_ids or []))
        if payload.step is None:
            return await self.start_suggest(payload)
        if payload.step == FIND_STEP:
            return await self.start_finds(payload, children)
        if payload.step == QUEUE_STEP:
            return await self.queue_found_songs(work, payload, children)
        return await self.end_discover(work, payload, children)

    # region Suggest and find

    async def start_suggest(self, payload: AddDiscoverPayload) -> ChildWorks:
        # The module does not know the queue: it is asked for as many more as the queue has, which may all come repeated
        radio_id = payload.radio_id
        async with self.session_factory() as session:
            radio_service = RadioService(session)
            seeds = await radio_service.find_seed_songs(radio_id, SEED_LIMIT)
            queue_keys = await radio_service.find_queue_keys(radio_id)
            await session.commit()
        if not seeds:
            raise PermanentError(f"Radio {radio_id} has no songs of its own to discover from")
        suggest_payload = SuggestPayload(
            module=payload.module,
            seed_ids=[seed.id for seed in seeds],
            limit=min(payload.count + len(queue_keys), SUGGEST_LIMIT),
            account_user_id=payload.suggest_account_user_id,
        )
        child = {
            "key": "suggest",
            "type": WorkType.SUGGEST,
            "payload": suggest_payload.to_payload(),
        }
        payload.step = FIND_STEP
        return ChildWorks(payload=payload.to_payload(), works=[child])

    async def start_finds(self, payload: AddDiscoverPayload, children: list[Work]) -> ChildWorks | AddDiscoverResult:
        # One find per suggested song the queue does not have, in the order of the suggestions
        suggested = self.find_child(children, "suggest")
        if suggested.last_error is not None:
            raise PermanentError(suggested.last_error)
        async with self.session_factory() as session:
            queue_keys = await RadioService(session).find_queue_keys(payload.radio_id)
            await session.commit()
        hints = drop_repeated_songs(SuggestResult.from_payload(suggested.result).hints, queue_keys)
        finds = []
        for hint in hints[:FIND_FACTOR * payload.count]:
            find_payload = FindPayload(
                wanted=hint,
                account_user_id=payload.account_user_id,
            )
            child = {
                "key": f"find_{len(finds)}",
                "type": WorkType.FIND_SONG,
                "payload": find_payload.to_payload(),
            }
            finds.append(child)
        if not finds:
            logger.info("Radio %s discover: no song to find", payload.radio_id)
            return AddDiscoverResult(song_ids=[])
        payload.step = QUEUE_STEP
        return ChildWorks(payload=payload.to_payload(), works=finds)

    def find_child(self, children: list[Work], key: str) -> Work:
        for child in children:
            if child.key == key:
                return child
        raise LookupError(f"The discover has no child {key}")

    # endregion

    # region Queue

    async def queue_found_songs(self, work: Work, payload: AddDiscoverPayload,
                                children: list[Work]) -> ChildWorks | AddDiscoverResult:
        # The first count songs found, in the order of the suggestions: the ones here or on their way go to the queue
        # now; the ones not here are imported and go to the queue at the end step, and so do the ones only a source
        # brings, imported from it
        entries = self.list_found_entries(payload, children)
        await self.save_found_songs(entries)
        song_ids = []
        source_founds = []
        for entry in entries:
            if entry["song_id"] is not None and entry["song_id"] not in song_ids:
                song_ids.append(entry["song_id"])
            elif entry["song_id"] is None and entry["found"] is not None and not entry["is_downloadable"]:
                source_founds.append(entry["found"])
        async with self.session_factory() as session:
            imported_ids = await self.find_songs_to_import(session, song_ids)
            queued_ids = []
            for song_id in song_ids:
                if song_id not in imported_ids:
                    queued_ids.append(song_id)
            await RadioService(session).add_songs(payload.radio_id, queued_ids, RadioSongOrigin.DISCOVERED,
                                                  work.created_at)
        imports = self.build_imports(payload, imported_ids, source_founds)
        if not imports:
            return AddDiscoverResult(song_ids=queued_ids)
        payload.step = END_STEP
        payload.song_ids = queued_ids
        payload.importing_find_keys = self.list_importing_find_keys(entries, imported_ids)
        return ChildWorks(payload=payload.to_payload(), works=imports)

    def list_found_entries(self, payload: AddDiscoverPayload, children: list[Work]) -> list[dict[str, Any]]:
        # The finds that found the song, in the order of the suggestions, count of them at most, each with its key, the
        # song of the library it found (none yet for a song found elsewhere), the song found elsewhere and whether a
        # module downloads it. That is decided here, once, so the whole step agrees on it
        entries = []
        for child in children:
            if len(entries) >= payload.count:
                break
            if child.type != WorkType.FIND_SONG or child.result is None:
                continue
            found_result = FindResult.from_payload(child.result)
            if found_result.song_id is None and found_result.found is None:
                continue
            is_downloadable = found_result.found is not None and self.is_downloadable_song(found_result.found)
            entry = {
                "key": child.key,
                "song_id": found_result.song_id,
                "found": found_result.found,
                "is_downloadable": is_downloadable,
            }
            entries.append(entry)
        return entries

    def list_importing_find_keys(self, entries: list[dict[str, Any]], imported_ids: list[int]) -> list[str]:
        # The keys of the finds whose songs wait for an import, of the songs or of their source
        keys = []
        for entry in entries:
            if entry["song_id"] is None and entry["found"] is not None and not entry["is_downloadable"]:
                keys.append(entry["key"])
            elif entry["song_id"] in imported_ids:
                keys.append(entry["key"])
        return keys

    def is_downloadable_song(self, found: FoundSource) -> bool:
        # A song found elsewhere becomes a song of its own when a running module downloads songs by one of its external
        # ids
        modules = self.registry.get_running_modules_with(ModuleCapability.DOWNLOAD_SONG)
        return self.registry.has_declared_external_id(found.hint.external_ids, modules)

    async def save_found_songs(self, entries: list[dict[str, Any]]) -> None:
        # The entries found elsewhere that a module downloads by its external ids get the song of their id: the one the
        # library has, unless it is in the trash, which leaves it without song, or a new one. Entries that share an
        # external id get the same new song, so the save never repeats one. A song another flow saved meanwhile with one
        # of those ids is looked for first, and a save that loses the race fails the step, which finds it when it runs
        # again
        downloadable_entries = []
        founds = []
        for entry in entries:
            if entry["song_id"] is None and entry["is_downloadable"]:
                downloadable_entries.append(entry)
                founds.append(entry["found"])
        async with self.session_factory() as session:
            existing_songs = await find_source_songs(session, founds)
            await session.commit()
            items = []
            item_index_by_triple = {}
            item_index_by_position = {}
            for position, found in enumerate(founds):
                if existing_songs[position] is not None:
                    continue
                triples = self.list_external_id_triples(found)
                item_index = None
                for triple in triples:
                    if triple in item_index_by_triple:
                        item_index = item_index_by_triple[triple]
                        break
                if item_index is None:
                    item_index = len(items)
                    items.append(self.build_found_song_item(found))
                    for triple in triples:
                        item_index_by_triple[triple] = item_index
                item_index_by_position[position] = item_index
            saved_songs = []
            if items:
                saved_songs = await SongService(session).save(items)
        for position, entry in enumerate(downloadable_entries):
            existing_song = existing_songs[position]
            if existing_song is None:
                entry["song_id"] = saved_songs[item_index_by_position[position]].id
            elif existing_song.deleted_at is None:
                entry["song_id"] = existing_song.id

    def list_external_id_triples(self, found: FoundSource) -> list[tuple[str, str, str]]:
        triples = []
        for external_id in found.hint.external_ids:
            triples.append((external_id.provider, external_id.key_type, external_id.external_id))
        return triples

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

    async def find_songs_to_import(self, session: AsyncSession, song_ids: list[int]) -> list[int]:
        # The songs whose file is not there nor on its way, the new ones and the ones whose download failed, and the
        # ones asked for that no download has started yet, in the order given. A song that a download or an import has
        # open is on its way: another one would download it twice
        open_ids = await WorkService(session).find_song_ids_of_open_works([WorkType.SONG_DOWNLOAD, WorkType.IMPORT])
        import_ids = set()
        for song in await SongService(session).find_by_ids(song_ids):
            if song.id not in open_ids and (not is_here(song) or song.file_status == FileStatus.REQUESTED):
                import_ids.add(song.id)
        imported_ids = []
        for song_id in song_ids:
            if song_id in import_ids:
                imported_ids.append(song_id)
        return imported_ids

    def build_imports(self, payload: AddDiscoverPayload, imported_ids: list[int],
                      source_founds: list[FoundSource]) -> list[dict[str, Any]]:
        imports = []
        if imported_ids:
            songs_payload = ImportSongsPayload(
                song_ids=imported_ids,
                account_user_id=payload.account_user_id,
            )
            child = {
                "key": "import",
                "type": WorkType.IMPORT,
                "payload": songs_payload.to_payload(),
            }
            imports.append(child)
        for found in source_founds:
            source_payload = ImportSourcePayload(
                source=found.source,
                origin=SongOrigin.SINGLE_DOWNLOAD,
                hint=found.hint,
                account_user_id=payload.account_user_id,
            )
            child = {
                "key": f"import_source_{len(imports)}",
                "type": WorkType.IMPORT,
                "payload": source_payload.to_payload(),
            }
            imports.append(child)
        return imports

    async def end_discover(self, work: Work, payload: AddDiscoverPayload, children: list[Work]) -> AddDiscoverResult:
        # The songs the imports left with their file there go to the queue now, as they are then: the ones of the import
        # of songs first, then the ones imported from sources, up to count songs in all with the ones queued already. A
        # song whose download failed stays out
        song_ids = list(payload.song_ids)
        imported_songs = []
        for child in children:
            if child.type != WorkType.IMPORT or child.result is None:
                continue
            imported_songs.extend(ImportResult.from_payload(child.result).songs)
        async with self.session_factory() as session:
            song_service = SongService(session)
            current_ids = await song_service.find_current_song_ids(imported_songs)
            song_by_id = {}
            for song in await song_service.find_by_ids(current_ids):
                song_by_id[song.id] = song
            imported_ids = []
            for song_id in current_ids:
                if len(song_ids) + len(imported_ids) >= payload.count:
                    break
                if song_by_id[song_id].file_status in IMPORTED_FILE_STATUSES:
                    imported_ids.append(song_id)
            if imported_ids:
                await RadioService(session).add_songs(payload.radio_id, imported_ids, RadioSongOrigin.DISCOVERED,
                                                      work.created_at)
        return AddDiscoverResult(song_ids=song_ids + imported_ids)

    # endregion
