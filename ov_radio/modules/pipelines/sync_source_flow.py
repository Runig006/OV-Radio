import copy
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from ov_radio.database.base import utc_now
from ov_radio.models.playlist import Playlist
from ov_radio.models.song import SongOrigin
from ov_radio.models.work import Work, WorkType
from ov_radio.modules.errors.permanent_error import PermanentError
from ov_radio.modules.pipelines.child_works import ChildWorks
from ov_radio.modules.pipelines.payloads.import_source_payload import ImportSourcePayload
from ov_radio.modules.pipelines.payloads.sync_source_payload import SyncSourcePayload
from ov_radio.modules.pipelines.results.import_result import ImportResult
from ov_radio.modules.pipelines.results.sync_source_result import SyncSourceResult
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService

# The step of a sync after it asked for the import of its source
SAVE_STEP = "save"


class SyncSourceFlow:
    # One sync of one source of a playlist: it imports the source and writes its songs into the playlist, where the
    # songs of that source go, as they are then: a song merged meanwhile is the one it went into, and one gone or in the
    # trash is left out. The source keeps when it was attempted and synced, and its last error. payload:
    # SyncSourcePayload; the source is the one of the source_id of the work

    def __init__(self, session_factory: async_sessionmaker) -> None:
        self.session_factory = session_factory

    async def sync_source(self, work: Work) -> ChildWorks | SyncSourceResult:
        payload = SyncSourcePayload.from_payload(work.payload)
        if payload.step is None:
            return await self.start_import(work, payload)
        return await self.save_import(work, payload)

    async def start_import(self, work: Work, payload: SyncSourcePayload) -> ChildWorks:
        entry = await self.find_source_entry(work, payload)
        if entry is None:
            raise PermanentError(f"Source {work.source_id} is not in playlist {payload.playlist_id} any more")
        source = {
            "type": entry["type"],
            "ref": entry["ref"],
            "options": entry.get("options") or {},
        }
        import_payload = ImportSourcePayload(
            source=source,
            origin=SongOrigin.PLAYLIST_SYNC,
            hint=None,
            account_user_id=payload.account_user_id,
        )
        child = {
            "key": "import",
            "type": WorkType.IMPORT,
            "payload": import_payload.to_payload(),
        }
        payload.step = SAVE_STEP
        return ChildWorks(payload=payload.to_payload(), works=[child])

    async def save_import(self, work: Work, payload: SyncSourcePayload) -> SyncSourceResult:
        # An import that failed leaves the playlist as it was and the error in the source
        async with self.session_factory() as session:
            children = await WorkService(session).find_child_works([work.id])
        imported = children[0]
        async with self.session_factory() as session:
            if imported.last_error is not None:
                await self.save_source_state(session, work, payload, imported.last_error, False)
                raise PermanentError(imported.last_error)
            entry = await self.find_source_entry(work, payload)
            if entry is None:
                raise PermanentError(f"Source {work.source_id} left playlist {payload.playlist_id} while it synced")
            songs = ImportResult.from_payload(imported.result).songs
            song_ids = await SongService(session).find_current_song_ids(songs)
            await self.save_source_entries(session, work, payload, song_ids, entry["sync_deletes"])
            await self.save_source_state(session, work, payload, None, True)
        return SyncSourceResult(song_ids=song_ids)

    async def find_source_entry(self, work: Work, payload: SyncSourcePayload) -> dict[str, Any] | None:
        # The source of the work inside its playlist; None when the playlist or the source is gone
        async with self.session_factory() as session:
            playlists = await PlaylistService(session).find_by_ids([payload.playlist_id])
        if not playlists:
            return None
        for entry in playlists[0].sources or []:
            if entry["id"] == work.source_id:
                return entry
        return None

    async def save_source_entries(self, session: AsyncSession, work: Work, payload: SyncSourcePayload,
                                  song_ids: list[int], sync_deletes: bool) -> None:
        playlist = await self.find_playlist(session, payload.playlist_id)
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

    async def save_source_state(self, session: AsyncSession, work: Work, payload: SyncSourcePayload,
                                error: str | None, synced: bool) -> None:
        playlist = await self.find_playlist(session, payload.playlist_id)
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
        # Locked until the save: songs added or removed by hand meanwhile are not lost when its entries are written
        # again
        playlists = await PlaylistService(session).find_locked_by_ids([playlist_id])
        if not playlists:
            return None
        return playlists[0]
