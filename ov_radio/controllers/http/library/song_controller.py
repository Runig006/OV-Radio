from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import require_permission
from ov_radio.controllers.http.base.basic_crud_controller import MAXIMUM_PAGE_SIZE
from ov_radio.controllers.http.base.mergeable_crud_controller import MergeableCrudController
from ov_radio.database import get_session
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.base import utc_now
from ov_radio.models.song import CATALOG_FILE_STATUSES, Song
from ov_radio.models.user import Permission
from ov_radio.models.work import WorkType
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs import song_candidates
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.files.backend_builder import get_file_service
from ov_radio.services.files.song_stream import (
    SONG_MEDIA_TYPE,
    build_download_entries,
    build_download_response,
    build_stream_response,
)
from ov_radio.services.ws.ws_hub import get_ws_hub
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker
from ov_radio.workers.system.file_placement_worker import get_file_placement_worker


class SongController(MergeableCrudController):
    PREFIX: str = "songs"
    SERVICE_CLASS: type[BasicCrudService] = SongService

    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_EDIT

    SAVE_FIELDS: frozenset[str] = frozenset({
        "title",
        "aliases",
        "variant",
        "info_status",
        "block_meta",
        "expires_at",
        "module_comments",
        "artists",
        "genre_ids",
        "albums",
        "external_ids",
    })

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
            raise InvalidInputError("No module looks for the metadata of songs")

        # Empty modules: every running meta module runs; the songs themselves are left as they are
        for name in modules:
            if name not in running_names:
                raise InvalidInputError(f"{name} is not a running meta module")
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
        key_type: str = Body(embed=True),
        external_id: str = Body(embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> dict[str, int]:
        await song_candidates.pick_song_candidate(session, id, module, provider, key_type, external_id)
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
            raise NotFoundError(f"Songs {missing_ids} do not exist")
        return songs

    # endregion

    # region File

    async def stream_song_file(self, id: int, request: Request, session: AsyncSession = Depends(get_session)) -> Response:
        # The file of the song, streamed by the backend with ranges; 404 (LookupError) when the song has none
        songs = await self.find_songs(session, [id])
        song = songs[0]
        if song.file is None or song.size is None:
            raise NotFoundError(f"Song {id} has no file")
        ref = song.file
        size = song.size

        # The database is not needed while the file is read
        await session.commit()
        return await build_stream_response(get_file_service(), ref, size, request, SONG_MEDIA_TYPE)

    async def download_song_files(
        self,
        request: Request,
        ids: list[int] = Query(min_length=1, max_length=MAXIMUM_PAGE_SIZE),
        session: AsyncSession = Depends(get_session),
    ) -> Response:
        # The files of the songs for the user to keep: one song is its file, more go in one zip, in the order asked. Only a
        # song in the catalog has a file to give
        song_ids = list(dict.fromkeys(ids))
        songs_by_id = {}
        for song in await self.find_songs(session, song_ids):
            songs_by_id[song.id] = song
        songs = []
        without_file_ids = []
        for song_id in song_ids:
            song = songs_by_id[song_id]
            if song.file_status not in CATALOG_FILE_STATUSES or song.file is None or song.size is None:
                without_file_ids.append(song_id)
            songs.append(song)
        if without_file_ids:
            raise InvalidInputError(f"Songs {without_file_ids} have no file in the catalog")
        entries = build_download_entries(songs)

        # The database is not needed while the files are read
        await session.commit()
        return await build_download_response(get_file_service(), entries, request)

    async def cut_song_file(
        self,
        id: int = Body(embed=True),
        start_ms: int = Body(ge=0, embed=True),
        end_ms: int = Body(gt=0, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        # Only the audio from start_ms to end_ms stays in the file of the song; the song is locked while it is cut, so
        # nothing places or tags the file at the same time, and its checksum and its duration are taken again
        songs = await SongService(session).find_locked_by_ids([id])
        if not songs:
            raise NotFoundError(f"Song {id} does not exist")
        song = songs[0]
        if song.file_status not in CATALOG_FILE_STATUSES or song.file is None:
            raise InvalidInputError(f"Song {id} has no file in the catalog to cut")

        file_service = get_file_service()
        await file_service.cut(song.file, start_ms, end_ms)
        song.md5, song.size = await file_service.checksum(song.file)
        song.duration = await file_service.measure_duration(song.file)
        await session.commit()
        get_ws_hub().publish_change("songs", [id], [])

    # Every placed song gets its file written again by the placement worker, which tells the front song by song
    async def retag_songs(self) -> dict[str, int]:
        queued = await get_file_placement_worker().enqueue_placed()
        return {"queued": queued}

    # endregion

    def build_router(self) -> APIRouter:
        router = super().build_router()
        view = [Depends(require_permission(self.VIEW_PERMISSION))]
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/scrape", self.scrape_songs, methods=["POST"], status_code=202, name="scrape", dependencies=manage)
        router.add_api_route("/downloads", self.list_song_downloads, methods=["QUERY"], name="downloads", dependencies=manage)
        router.add_api_route("/redownload", self.queue_redownload, methods=["POST"], status_code=202, name="redownload",
                             dependencies=manage)
        router.add_api_route("/candidates", self.find_song_candidates, methods=["QUERY"], name="candidates",
                             dependencies=manage)
        router.add_api_route("/pick", self.pick_song_candidate, methods=["POST"], status_code=202, name="pick",
                             dependencies=manage)
        router.add_api_route("/cut", self.cut_song_file, methods=["POST"], status_code=204, name="cut", dependencies=manage)
        router.add_api_route("/retag", self.retag_songs, methods=["POST"], status_code=202, name="retag",
                             dependencies=[Depends(require_permission(Permission.USERS_MANAGE))])
        router.add_api_route("/{id}/file", self.stream_song_file, methods=["GET"], name="file", dependencies=view)
        router.add_api_route("/download", self.download_song_files, methods=["GET"], name="download", dependencies=view)
        return router
