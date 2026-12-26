from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import utc_now
from ov_radio.models.playlist import Playlist
from ov_radio.models.radio import Radio
from ov_radio.models.work import Work, WorkType
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.logs.work_log_tracker import get_work_log_tracker
from ov_radio.workers.pipelines.basic_pipeline_worker import BasicPipelineWorker

# Works listed per group of a worker; the rest only counts
WAITING_LIMIT = 50


class WorkerStatusService:
    # What each pipeline worker is doing: the works it runs now, since when and their last log line; the queued ones,
    # due and waiting for a slot; the scheduled ones, due later; and the waiting ones, parents that wait for their
    # children. The next first

    def __init__(self, session: AsyncSession):
        self.work_service = WorkService(session)
        self.playlist_service = PlaylistService(session)
        self.radio_service = RadioService(session)
        self.setting_service = SettingService(session)

    async def build_status(self, workers: list[BasicPipelineWorker]) -> dict[str, Any]:
        statuses = []
        for worker in workers:
            statuses.append(await self.build_worker_status(worker))
        return {
            "workers": statuses,
        }

    async def build_worker_status(self, worker: BasicPipelineWorker) -> dict[str, Any]:
        # Copied first: the loop of the worker changes them while this waits on the database
        started_at_by_id = dict(worker.running_started_at)
        running_ids = list(started_at_by_id)
        types = list(worker.WORK_TYPES)

        now = utc_now()

        running_works = await self.work_service.find_by_ids(running_ids)
        queued_works = await self.work_service.find_waiting_works(types, running_ids, WAITING_LIMIT, now, True)
        queued_total = await self.work_service.count_waiting_works(types, running_ids, now, True)
        scheduled_works = await self.work_service.find_waiting_works(types, running_ids, WAITING_LIMIT, now, False)
        scheduled_total = await self.work_service.count_waiting_works(types, running_ids, now, False)
        waiting_works = await self.work_service.find_works_waiting_for_children(types, WAITING_LIMIT)
        waiting_total = await self.work_service.count_works_waiting_for_children(types)
        listed_works = running_works + queued_works + scheduled_works + waiting_works
        playlists_by_id = await self.find_playlists(listed_works)
        radios_by_id = await self.find_radios(listed_works)

        tracker = get_work_log_tracker()
        running = []
        for work in running_works:
            item = self.serialize_work(work, playlists_by_id, radios_by_id)
            item["started_at"] = started_at_by_id[work.id].isoformat()
            item["last_line"] = tracker.find_last_line(work.id)
            running.append(item)
        queued = []
        for work in queued_works:
            queued.append(self.serialize_work(work, playlists_by_id, radios_by_id))
        scheduled = []
        for work in scheduled_works:
            scheduled.append(self.serialize_work(work, playlists_by_id, radios_by_id))
        waiting = []
        for work in waiting_works:
            waiting.append(self.serialize_work(work, playlists_by_id, radios_by_id))

        return {
            "name": worker.NAME,
            "parallel_works": await worker.read_parallel_works(),
            "is_paused": worker.is_paused,
            "running": running,
            "queued": queued,
            "queued_total": queued_total,
            "scheduled": scheduled,
            "scheduled_total": scheduled_total,
            "waiting": waiting,
            "waiting_total": waiting_total,
            "blocks": await worker.list_module_blocks(),
        }

    async def find_playlists(self, works: list[Work]) -> dict[int, Playlist]:
        playlist_ids = set()
        for work in works:
            if work.payload.get("playlist_id") is not None:
                playlist_ids.add(work.payload["playlist_id"])
        playlists_by_id = {}
        for playlist in await self.playlist_service.find_plain_by_ids(sorted(playlist_ids)):
            playlists_by_id[playlist.id] = playlist
        return playlists_by_id

    async def find_radios(self, works: list[Work]) -> dict[int, Radio]:
        radio_ids = set()
        for work in works:
            if work.payload.get("radio_id") is not None:
                radio_ids.add(work.payload["radio_id"])
        radios_by_id = {}
        for radio in await self.radio_service.find_plain_by_ids(sorted(radio_ids)):
            radios_by_id[radio.id] = radio
        return radios_by_id

    def serialize_work(self, work: Work, playlists_by_id: dict[int, Playlist],
                       radios_by_id: dict[int, Radio]) -> dict[str, Any]:
        # What the work is about: the source it reads, or the songs it looks at and the modules that run on them. A
        # parent that has just started to wait for its children has no run_at
        playlist_id = work.payload.get("playlist_id")
        playlist = playlists_by_id.get(playlist_id)
        playlist_name = None
        if playlist is not None:
            playlist_name = playlist.name
        radio_id = work.payload.get("radio_id")
        radio = radios_by_id.get(radio_id)
        radio_name = None
        if radio is not None:
            radio_name = radio.name
        run_at = None
        if work.run_at is not None:
            run_at = work.run_at.isoformat()
        return {
            "id": work.id,
            "type": WorkType(work.type).name.lower(),
            "parent_id": work.parent_id,
            "playlist_id": playlist_id,
            "playlist_name": playlist_name,
            "radio_id": radio_id,
            "radio_name": radio_name,
            "source": self.find_work_source(work, playlist),
            "song_count": len(work.payload.get("song_ids") or []),
            "modules": work.payload.get("modules", []),
            "attempts": work.attempts,
            "last_error": work.last_error,
            "run_at": run_at,
            "started_at": None,
            "last_line": None,
        }

    def find_work_source(self, work: Work, playlist: Playlist | None) -> dict[str, Any] | None:
        # A work with a source in its payload (a download, an import of a source, the load of a source of a radio), or a
        # sync, whose source is in its playlist
        if work.payload.get("source") is not None:
            return {
                "type": work.payload["source"]["type"],
                "ref": work.payload["source"]["ref"],
            }
        if work.type != WorkType.SYNC_SOURCE or playlist is None:
            return None
        for entry in playlist.sources or []:
            if entry["id"] == work.source_id:
                return {
                    "type": entry["type"],
                    "ref": entry["ref"],
                }
        return None
