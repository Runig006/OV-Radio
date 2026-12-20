from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.basic_crud_controller import MAXIMUM_PAGE_SIZE, BasicCrudController
from ov_radio.database import get_session
from ov_radio.models.base import utc_now
from ov_radio.models.song import Song
from ov_radio.models.user import Permission
from ov_radio.models.work import WorkType
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs import song_candidates
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker


class SongController(BasicCrudController):
    PREFIX: str = "songs"
    SERVICE_CLASS: type[BasicCrudService] = SongService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_MANAGE

    async def scrape_songs(
        self,
        ids: list[int] = Body(min_length=1, max_length=MAXIMUM_PAGE_SIZE, embed=True),
        modules: list[str] = Body(default=[], embed=True),
    ) -> dict[str, Any]:
        # Without a meta module nobody would look for the songs
        running_names = []
        for module in get_module_registry().get_running_modules_with(ModuleCapability.META):
            running_names.append(module.name)
        if not running_names:
            raise ValueError("No module looks for the metadata of songs")

        # Empty modules: every running meta module runs; the songs themselves are left as they are
        for name in modules:
            if name not in running_names:
                raise ValueError(f"{name} is not a running meta module")
        await get_meta_worker().queue_songs(ids, modules)
        return {"queued": len(ids)}

    # region Find

    # The search of one song by hand, for when the automatic one is not trusted, and the candidate the user chooses. What
    # is written replaces what the song has for the search; nothing written searches as the automatic search does

    async def find_song_candidates(
        self,
        id: int = Body(embed=True),
        module: str | None = Body(default=None, embed=True),
        title: str | None = Body(default=None, embed=True),
        artist_ids: list[int] | None = Body(default=None, embed=True),
        artist: str | None = Body(default=None, embed=True),
        album_id: int | None = Body(default=None, embed=True),
        album: str | None = Body(default=None, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, Any]]:
        return await song_candidates.find_song_candidates(session, id, module, title, artist_ids, artist, album_id, album)

    async def pick_song_candidate(
        self,
        id: int = Body(embed=True),
        module: str = Body(embed=True),
        provider: str = Body(embed=True),
        external_id: str = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, int]:
        await song_candidates.pick_song_candidate(session, id, module, provider, external_id)
        return {"queued": 1}

    # endregion

    # region Redownload

    # A song is downloaded again by a running module that builds a source from one of the external ids the song has of
    # the keys the module declares. The new file replaces the old one and the song goes to meta again

    async def list_song_downloads(
        self,
        ids: list[int] = Body(min_length=1, max_length=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> list[dict[str, Any]]:
        # The modules that download at least one of the songs, each with how many of them it does
        count_by_module: dict[str, int] = {}
        for song in await self.find_songs(session, ids):
            for download in get_module_registry().list_song_downloads(song):
                count_by_module[download["module"]] = count_by_module.get(download["module"], 0) + 1
        downloads = []
        for module, count in count_by_module.items():
            download = {
                "module": module,
                "count": count,
            }
            downloads.append(download)
        return downloads

    async def queue_redownload(
        self,
        ids: list[int] = Body(min_length=1, max_length=MAXIMUM_PAGE_SIZE, embed=True),
        module: str = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, int]:
        # One work per song the module downloads; the songs it does not, and the ones with the same redownload waiting or
        # running, are skipped
        registry = get_module_registry()
        work_service = WorkService(session)
        items = []
        for song in await self.find_songs(session, ids):
            payload = {
                "song_id": song.id,
                "module": module,
            }
            if not self.is_song_download(registry.list_song_downloads(song), module):
                continue
            if await work_service.find_download_work(WorkType.REDOWNLOAD, payload) is not None:
                continue
            item = {
                "type": WorkType.REDOWNLOAD,
                "payload": payload,
                "run_at": utc_now(),
            }
            items.append(item)
        if items:
            await work_service.save(items)
            get_download_worker().wake_worker()
        return {"queued": len(items), "skipped": len(ids) - len(items)}

    def is_song_download(self, downloads: list[dict[str, str]], module: str) -> bool:
        for download in downloads:
            if download["module"] == module:
                return True
        return False

    async def find_songs(self, session: AsyncSession, song_ids: list[int]) -> list[Song]:
        songs = await SongService(session).find_by_ids(song_ids)
        found_ids = set()
        for song in songs:
            found_ids.add(song.id)
        missing_ids = sorted(set(song_ids) - found_ids)
        if missing_ids:
            raise LookupError(f"Songs {missing_ids} do not exist")
        return songs

    # endregion

    def build_router(self) -> APIRouter:
        router = super().build_router()
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/scrape", self.scrape_songs, methods=["POST"], status_code=202, name="scrape", dependencies=manage)
        router.add_api_route("/downloads", self.list_song_downloads, methods=["QUERY"], name="downloads", dependencies=manage)
        router.add_api_route("/redownload", self.queue_redownload, methods=["POST"], status_code=202, name="redownload",
                             dependencies=manage)
        router.add_api_route("/candidates", self.find_song_candidates, methods=["QUERY"], name="candidates",
                             dependencies=manage)
        router.add_api_route("/pick", self.pick_song_candidate, methods=["POST"], status_code=202, name="pick",
                             dependencies=manage)
        return router
