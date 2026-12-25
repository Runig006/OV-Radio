import asyncio
import copy
import shutil
from collections.abc import AsyncIterator
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.base import utc_now
from ov_radio.models.playlist import Playlist
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.song import Song
from ov_radio.models.work import Work
from ov_radio.modules.errors.module_off_error import ModuleOffError
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.module import Module
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_context_builder import ModuleContextBuilder
from ov_radio.modules.module_registry import ModuleRegistry
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.song_service import SongService
from ov_radio.workers.pipelines.meta_worker import get_meta_worker


class DownloadFlow:
    # Downloads to the database: the first module that takes the source owns it

    def __init__(self, session_factory: async_sessionmaker, registry: ModuleRegistry, cache_root: Path,
                 pack_size: int) -> None:
        self.session_factory = session_factory
        self.registry = registry
        self.cache_root = cache_root
        self.pack_size = pack_size

    async def download_source(self, work: Work, source: dict[str, Any], origin: int, hint: SongHint | None) -> None:
        # The cache dir of the flow goes away whatever happens. The hint is what the core believes the song of the source is,
        # None when nobody found it
        cache_dir = self.cache_root / str(work.id)
        cache_dir.mkdir(parents=True, exist_ok=True)
        try:
            async with self.session_factory() as session:
                try:
                    await self.offer_source_to_modules(session, work, source, origin, hint, cache_dir)
                except Exception as error:
                    # Whatever failed, the source keeps it: the front sees there that the sync ended
                    await session.rollback()
                    if work.playlist_id is not None:
                        await self.save_source_state(session, work, str(error), False)
                    raise
        finally:
            shutil.rmtree(cache_dir)

    async def offer_source_to_modules(self, session: AsyncSession, work: Work, source: dict[str, Any], origin: int,
                                      hint: SongHint | None, cache_dir: Path) -> None:
        # A module that is not running (switched off or failed to start) is not asked; when the type of the source is one
        # of its own and nobody else takes it, the work waits for it
        off_name = None
        for module in self.registry.get_modules_with(ModuleCapability.DOWNLOAD_SOURCE):
            if not self.registry.is_module_running(module.name):
                if off_name is None and source["type"] in module.SOURCE_TYPES:
                    off_name = module.name
                continue
            if await self.download_with_module(session, module, work, source, origin, hint, cache_dir):
                return

        if off_name is not None:
            raise ModuleOffError(f"Module {off_name} is switched off")
        raise LookupError(f"No module downloads sources of type {source['type']}")

    async def download_with_module(self, session: AsyncSession, module: Module, work: Work, source: dict[str, Any],
                                   origin: int, hint: SongHint | None, cache_dir: Path) -> bool:
        # False when the source is not the module's. The account of the call is the one of the user of the work, else the
        # server's. An account whose service refuses everything is blocked: a source of the types of its module is not
        # offered to it while the block lasts, and its next one after that is the probe. The refusal of a call blocks
        # that account only, and the work gets the error to wait for the block to end
        context = await ModuleContextBuilder(session).build_context(module, CallPurpose.DOWNLOAD, work.user_id, cache_dir)
        account_id = module.find_download_account_id(context)
        blocks = self.registry.blocks
        is_guarded = source["type"] in module.SOURCE_TYPES
        with blocks.guard_module_call(module.name, account_id, work.id, is_guarded) as is_probe:
            is_taken = await self.run_module_download(context, module, account_id, work, source, origin, hint)
            if is_probe and is_taken:
                blocks.end_probe_well(module.name, account_id, work.id)
        return is_taken

    async def run_module_download(self, context: ModuleContext, module: Module, account_id: int | None, work: Work,
                                  source: dict[str, Any], origin: int, hint: SongHint | None) -> bool:
        session = context.session
        result = await module.download_source(source, origin, context, hint)

        # False: not mine, next module
        if result is False:
            return False

        # True: mine and up to date
        if result is True:
            if work.playlist_id is not None:
                await self.save_source_state(session, work, None, True)
            return True

        # The songs: this module owns the source
        await self.consume_songs(session, module, account_id, work, source, result)
        return True

    async def consume_songs(self, session: AsyncSession, module: Module, account_id: int | None, work: Work,
                            source: dict[str, Any], songs: AsyncIterator[tuple[Song, bool]]) -> None:
        # Each song is remembered now, since meta may merge it at any moment. Only the songs downloaded now go to meta,
        # in packs as they fill; the rest of the pack goes when the loop ends or breaks
        ordered_ids = []
        external_id_by_song_id: dict[int, dict[str, Any]] = {}
        pack = []
        try:
            async for song, is_downloaded in songs:
                if song.id is None:
                    raise ValueError(f"Module {module.name} yielded a song it did not save")
                ordered_ids.append(song.id)
                await self.remember_external_id(session, song.id, external_id_by_song_id)
                if work.radio_id is not None:
                    await self.add_radio_song(work, song.id, external_id_by_song_id)
                if is_downloaded:
                    pack.append(song.id)
                    # The first song downloaded proves the service answers: a long source does not hold the other works
                    self.registry.blocks.end_probe_well(module.name, account_id, work.id)
                if len(pack) >= self.pack_size:
                    await get_meta_worker().queue_songs(pack, [], work.user_id)
                    pack = []
        except (Exception, asyncio.CancelledError):
            # The songs already downloaded still go to meta: the next run finds them as known ones and would not send them
            await session.rollback()
            await get_meta_worker().queue_songs(pack, [], work.user_id)
            raise
        await get_meta_worker().queue_songs(pack, [], work.user_id)

        if work.playlist_id is not None:
            # Meta may have merged some of the songs meanwhile: the playlist gets the songs that have their external ids now
            current_ids = await self.replace_merged_ids(ordered_ids, external_id_by_song_id)
            await self.save_source_entries(session, work, current_ids, source["sync_deletes"])
            await self.save_source_state(session, work, None, True)

    async def remember_external_id(self, session: AsyncSession, song_id: int,
                                   external_id_by_song_id: dict[int, dict[str, Any]]) -> None:
        # The first external id of the song when it has one; a merged song is found again by it
        songs = await SongService(session).find_by_ids([song_id])
        for song in songs:
            if not song.external_ids:
                continue
            first_external_id = song.external_ids[0]
            external_id_by_song_id[song.id] = {
                "provider": first_external_id.provider,
                "key_type": first_external_id.key_type,
                "external_id": first_external_id.external_id,
            }

    async def replace_merged_ids(self, ordered_ids: list[int],
                                 external_id_by_song_id: dict[int, dict[str, Any]]) -> list[int]:
        # A new session: the session of the flow remembers the old rows. Each remembered external id gives the song
        # that has it now; an id without remembered external id stays as it is
        remembered_ids = list(external_id_by_song_id.keys())
        current_id_by_song_id = {}
        async with self.session_factory() as session:
            for start in range(0, len(remembered_ids), self.pack_size):
                stretch = remembered_ids[start:start + self.pack_size]
                items = []
                for song_id in stretch:
                    item = {"external_ids": [external_id_by_song_id[song_id]]}
                    items.append(item)
                song_id_by_triple = await SongService(session).find_song_ids_by_external_id_triples(items)
                for song_id in stretch:
                    external_id = external_id_by_song_id[song_id]
                    triple = (external_id["provider"], external_id["key_type"], external_id["external_id"])
                    if triple in song_id_by_triple:
                        current_id_by_song_id[song_id] = song_id_by_triple[triple]

        current_ids = []
        for song_id in ordered_ids:
            current_ids.append(current_id_by_song_id.get(song_id, song_id))
        return current_ids

    # region Radio of the source

    async def add_radio_song(self, work: Work, song_id: int, external_id_by_song_id: dict[int, dict[str, Any]]) -> None:
        # The song goes to the end of the queue as soon as it is there, with the id meta merged it into when it did. It
        # is temporary when it is new and no playlist has it; an old one keeps what it has, a temporary one gets its time
        # extended. A song that is deleted meanwhile is left out. The download of an autodiscover has the target of its
        # discover: the song goes in as discovered, unless the queue has that many discovered songs already
        remembered = {}
        if song_id in external_id_by_song_id:
            remembered[song_id] = external_id_by_song_id[song_id]
        current_ids = await self.replace_merged_ids([song_id], remembered)
        current_id = current_ids[0]
        async with self.session_factory() as session:
            radio_service = RadioService(session)
            try:
                await radio_service.check_radio_exists(work.radio_id)
            except NotFoundError as error:
                raise PermanentError(str(error)) from error
            song_service = SongService(session)
            songs = await song_service.find_by_ids([current_id])
            if not songs or songs[0].deleted_at is not None:
                return
            playlist_ids = await song_service.find_playlist_ids([current_id])
            is_new = songs[0].created_at >= work.created_at and not playlist_ids
            if is_new or songs[0].expires_at is not None:
                song_hours = await SettingService(session).get_value("radios.song_hours")
                item = {
                    "id": current_id,
                    "expires_at": utc_now() + timedelta(hours=song_hours),
                }
                await song_service.save([item])
            if "target" in work.payload:
                await radio_service.add_songs(work.radio_id, [current_id], RadioSongOrigin.DISCOVERED, work.payload["target"])
            else:
                await radio_service.add_songs(work.radio_id, [current_id], RadioSongOrigin.SOURCE)

    # endregion

    # region Playlist of the source

    async def save_source_entries(self, session: AsyncSession, work: Work, song_ids: list[int],
                                  sync_deletes: bool) -> None:
        playlist = await self.find_playlist(session, work.playlist_id)
        if playlist is None:
            return

        # Each song once, in order
        new_entries = []
        wanted_ids = set()
        for song_id in song_ids:
            if song_id not in wanted_ids:
                wanted_ids.add(song_id)
                new_entry = {
                    "song_id": song_id,
                    "source_id": work.source_id,
                }
                new_entries.append(new_entry)

        # Entries of other sources stay; the block of this source goes where its first old entry was
        other_entries = []
        old_entries = []
        insert_position = None
        for playlist_song in playlist.playlist_songs:
            entry = {
                "song_id": playlist_song.song_id,
                "source_id": playlist_song.source_id,
            }
            if playlist_song.source_id != work.source_id:
                other_entries.append(entry)
                continue
            if insert_position is None:
                insert_position = len(other_entries)
            if not sync_deletes and playlist_song.song_id not in wanted_ids:
                old_entries.append(entry)
        if insert_position is None:
            insert_position = len(other_entries)

        songs = other_entries[:insert_position] + new_entries + old_entries + other_entries[insert_position:]
        item = {
            "id": playlist.id,
            "songs": songs,
        }
        await PlaylistService(session).save([item])

    async def save_source_state(self, session: AsyncSession, work: Work, error: str | None, synced: bool) -> None:
        playlist = await self.find_playlist(session, work.playlist_id)
        if playlist is None:
            return

        # The list is copied so the JSON column sees the change
        sources = copy.deepcopy(playlist.sources)
        now = utc_now().isoformat()
        found = False
        for source in sources:
            if source["id"] == work.source_id:
                found = True
                source["attempted_at"] = now
                source["last_error"] = error
                if synced:
                    source["synced_at"] = now

        # A source the user removed meanwhile is not saved back
        if found:
            item = {
                "id": playlist.id,
                "sources": sources,
            }
            await PlaylistService(session).save([item])

    async def find_playlist(self, session: AsyncSession, playlist_id: int) -> Playlist | None:
        # Locked until the save: songs added or removed by hand meanwhile are not lost when its entries are written again
        playlists = await PlaylistService(session).find_locked_by_ids([playlist_id])
        if not playlists:
            return None
        return playlists[0]

    # endregion
