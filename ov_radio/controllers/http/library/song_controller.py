from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import current_user, require_permission
from ov_radio.controllers.http.base.basic_crud_controller import MAXIMUM_PAGE_SIZE
from ov_radio.controllers.http.base.mergeable_crud_controller import MergeableCrudController
from ov_radio.database.sessions import get_session
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.song import CATALOG_FILE_STATUSES, FileStatus, Song
from ov_radio.models.user import Permission, User
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs import song_candidates, song_finder
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.hint_reader import read_song_hint
from ov_radio.modules.songs.song_candidate import SongCandidate
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.repositories.basic_repository import check_list_filter
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backend_builder import get_file_service
from ov_radio.services.files.song_stream import (
    SONG_MEDIA_TYPE,
    build_single_download_response,
    build_stream_response,
    build_zip_download_response,
    create_download_ticket,
    find_download_filter,
)
from ov_radio.workers.pipelines.download_worker import get_download_worker
from ov_radio.workers.pipelines.meta_worker import get_meta_worker
from ov_radio.workers.system.file_placement_worker import get_file_placement_worker

# The module that measures the gain of a song: the only one a cut asks for, the tags stay as they are
LOUDNESS_MODULE = "loudness"

# The gain a user can give a song, in dB up or down
MAXIMUM_GAIN_DB = 60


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
        "replaygain_track_gain",
        "module_comments",
        "artists",
        "genre_ids",
        "albums",
        "external_ids",
    })

    def check_save_fields(self, item: dict[str, Any]) -> None:
        super().check_save_fields(item)
        if "replaygain_track_gain" not in item:
            return
        gain = item["replaygain_track_gain"]
        if isinstance(gain, bool) or not isinstance(gain, (int, float)):
            raise InvalidInputError("The gain of a song is a number of dB")
        if not -MAXIMUM_GAIN_DB <= gain <= MAXIMUM_GAIN_DB:
            raise InvalidInputError(f"The gain of a song goes from -{MAXIMUM_GAIN_DB} to {MAXIMUM_GAIN_DB} dB")

    async def delete_models(
        self,
        ids: list[int] = Body(embed=True),
        trash: bool = Body(default=True, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        # trash true sends the songs to the trash; false deletes them for good, the ones in the trash too
        await SongService(session).delete(ids, trash)

    async def restore_songs(
        self,
        ids: list[int] = Body(min_length=1, max_length=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, list[int]]:
        # Songs of the trash only. The ones a running module can download come back REQUESTED and are queued; the others
        # stay in the trash, the local module has no way to download them again
        songs = await self.find_songs(session, ids)
        not_deleted_ids = []
        for song in songs:
            if song.deleted_at is None:
                not_deleted_ids.append(song.id)
        if not_deleted_ids:
            raise InvalidInputError(f"Songs {not_deleted_ids} are not in the trash")

        registry = get_module_registry()
        running_modules = registry.get_running_modules_with(ModuleCapability.DOWNLOAD_SONG)
        downloadable_ids = registry.find_declared_song_ids(songs, running_modules)
        not_downloadable_ids = []
        items = []
        for song in songs:
            if song.id not in downloadable_ids:
                not_downloadable_ids.append(song.id)
                continue
            item = {
                "id": song.id,
                "deleted_at": None,
                "file_status": FileStatus.REQUESTED,
                "expires_at": None,
            }
            items.append(item)
        if items:
            await SongService(session).save(items)
        await get_download_worker().queue_songs(downloadable_ids, user.id)
        return {
            "restored": downloadable_ids,
            "not_downloadable": not_downloadable_ids,
        }

    async def scrape_songs(
        self,
        ids: list[int] = Body(min_length=1, max_length=MAXIMUM_PAGE_SIZE, embed=True),
        modules: list[str] = Body(default=[], embed=True),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # Without a meta module nobody would look for the songs
        running_names = []
        for module in get_module_registry().get_running_modules_with(ModuleCapability.ADD_META):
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
        candidate: dict[str, Any] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, int]:
        # The candidate as find_song_candidates answered it
        try:
            picked = SongCandidate.from_dict(candidate)
        except KeyError as error:
            raise InvalidInputError(f"The candidate has no {error}") from error
        await song_candidates.pick_song_candidate(session, id, module, picked, user.id)
        return {"queued": 1}

    # endregion

    # region Found

    # The search by hand of a song the user wants: the songs of the library, and the ones every module that finds songs
    # found, with the source a download module takes. Nothing is saved: the user adds one as any download, with its source
    # and its hint, and brings back one of the trash with restore. A song a module knows, as a ghost of an album, comes as
    # its hint instead of the title, artists and duration: the hint of each found song is then the ghost with the file of
    # that one, so its download is named as the ghost

    async def list_found_songs(
        self,
        title: str | None = Body(default=None, embed=True),
        artists: list[str] = Body(default_factory=list, embed=True),
        duration: float | None = Body(default=None, embed=True),
        hint: dict[str, Any] | None = Body(default=None, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        ghost = None
        if hint is not None:
            ghost = read_song_hint(hint)
            wanted = ghost
        elif title is None or title.strip() == "":
            raise InvalidInputError("The search needs a title or a hint")
        else:
            wanted = SongHint(
                title=title,
                artists=artists,
                duration=duration,
            )
        found = await song_finder.list_found_songs(session, wanted, user.id)
        library = []
        for song in found["library"]:
            library.append(self.serialize_library_song(song))
        results = []
        for answer in found["answers"]:
            if "error" in answer:
                results.append(answer)
                continue
            songs = []
            for index, found_source in enumerate(answer["found"]):
                songs.append(self.serialize_found_source(found_source, answer["songs"][index], ghost))
            result = {
                "module": answer["module"],
                "songs": songs,
            }
            results.append(result)
        return {
            "library": library,
            "results": results,
        }

    def serialize_library_song(self, song: Song) -> dict[str, Any]:
        artists = []
        for artist_song in song.artist_songs:
            artists.append(artist_song.artist.name)
        album = None
        primary_album = song.get_primary_album()
        if primary_album is not None:
            album = primary_album.name
        return {
            "id": song.id,
            "title": song.title,
            "variant": song.variant,
            "artists": artists,
            "album": album,
            "duration": song.duration,
            "file_status": song.file_status,
        }

    def serialize_found_source(self, found: FoundSource, library_song: Song | None,
                               ghost: SongHint | None) -> dict[str, Any]:
        # A found song the library has carries the id of that song and whether it is in the trash
        song_id = None
        is_deleted = False
        if library_song is not None:
            song_id = library_song.id
            is_deleted = library_song.deleted_at is not None
        download_hint = found.hint
        if ghost is not None:
            download_hint = ghost.with_found_file(found.hint)
        return {
            "title": found.hint.title,
            "variant": found.hint.variant,
            "artists": found.hint.artists,
            "album": found.hint.album,
            "duration": found.hint.duration,
            "source": found.source,
            "hint": download_hint.to_payload(),
            "song_id": song_id,
            "deleted": is_deleted,
        }

    # endregion

    # region Redownload

    # The songs a running module can download are queued as one download of songs: the modules are asked in their order
    # and the first that can takes each song. The new file replaces the old one and the song goes to meta again

    async def queue_redownload(
        self,
        ids: list[int] = Body(min_length=1, max_length=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, int]:
        # The songs no running module can download are skipped, and so are the ones already waiting or running in a download
        registry = get_module_registry()
        songs = await self.find_songs(session, ids)
        running_modules = registry.get_running_modules_with(ModuleCapability.DOWNLOAD_SONG)
        downloadable_ids = registry.find_declared_song_ids(songs, running_modules)
        queued_ids = await get_download_worker().queue_songs(downloadable_ids, user.id)
        return {
            "queued": len(queued_ids),
            "skipped": len(songs) - len(queued_ids),
        }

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

    def build_catalog_filter(self, list_filter: dict[str, Any]) -> dict[str, Any]:
        # The filter with only the songs that have their file in the catalog: the file statuses it asks for that are in
        # the catalog, or all of them when it asks for none
        filters = list_filter.get("filters") or {}
        if not isinstance(filters, dict):
            raise InvalidInputError("The filters of a list are an object")
        file_statuses = []
        if "file_statuses" in filters:
            for file_status in check_list_filter("file_statuses", filters["file_statuses"]):
                if file_status in CATALOG_FILE_STATUSES:
                    file_statuses.append(file_status)
        else:
            file_statuses = list(CATALOG_FILE_STATUSES)
        catalog_filters = dict(filters)
        catalog_filters["file_statuses"] = file_statuses
        catalog_filter = dict(list_filter)
        catalog_filter["filters"] = catalog_filters
        return catalog_filter

    async def read_download_head(self, session: AsyncSession, list_filter: dict[str, Any]) -> dict[str, Any]:
        # The first song of the filter and how many songs match in all, the only read that is not in batches
        page = {
            "limit": 1,
        }
        head = await SongService(session).list_models(list_filter, page)
        if head["total"] == 0:
            raise InvalidInputError("No song with a file in the catalog matches the filter")
        return head

    async def prepare_song_download(
        self,
        list_filter: dict[str, Any] = Body(alias="filter", embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # The download of the songs a filter of the song lists matches. The ticket keeps the filter, not the songs: they
        # are read, in batches, when the download goes
        catalog_filter = self.build_catalog_filter(list_filter)
        head = await self.read_download_head(session, catalog_filter)
        return {
            "ticket": create_download_ticket(user.id, catalog_filter),
            "total": head["total"],
        }

    async def download_song_files(
        self,
        request: Request,
        ticket: str = Query(),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> Response:
        # The files of the songs of a ticket for the user to keep, in the order of its filter: one song is its file, more
        # go in one zip. The ticket can be used again until it expires, so a download can resume
        list_filter = find_download_filter(ticket, user.id)
        head = await self.read_download_head(session, list_filter)

        # The database is not needed while the files are read
        await session.commit()
        if head["total"] == 1:
            return await build_single_download_response(get_file_service(), head["items"][0], request)
        return build_zip_download_response(get_file_service(), list_filter)

    async def cut_song_file(
        self,
        id: int = Body(embed=True),
        start_ms: int = Body(ge=0, embed=True),
        end_ms: int = Body(gt=0, embed=True),
        session: AsyncSession = Depends(get_session),
    ) -> None:
        # Only the audio from start_ms to end_ms stays in the file of the song; the song is locked while it is cut, so
        # nothing places or tags the file at the same time, and its checksum and its duration are taken again. The gain was
        # of the whole audio: it goes, and the loudness module measures the song again
        service = SongService(session)
        songs = await service.find_locked_by_ids([id])
        if not songs:
            raise NotFoundError(f"Song {id} does not exist")
        song = songs[0]
        if song.file_status not in CATALOG_FILE_STATUSES or song.file is None:
            raise InvalidInputError(f"Song {id} has no file in the catalog to cut")

        file_service = get_file_service()
        await file_service.cut(song.file, start_ms, end_ms)
        md5, size = await file_service.checksum(song.file)
        item = {
            "id": id,
            "md5": md5,
            "size": size,
            "duration": await file_service.measure_duration(song.file),
            "replaygain_track_gain": None,
            "replaygain_track_peak": None,
        }
        await service.save([item])
        await get_meta_worker().queue_songs([id], [LOUDNESS_MODULE])

    # Every placed song gets its file written again by the placement worker, which tells the front song by song
    async def retag_songs(self) -> dict[str, int]:
        queued = await get_file_placement_worker().enqueue_placed()
        return {"queued": queued}

    # endregion

    def build_router(self) -> APIRouter:
        router = super().build_router()
        view = [Depends(require_permission(self.VIEW_PERMISSION))]
        manage = [Depends(require_permission(self.MANAGE_PERMISSION))]
        router.add_api_route("/restore", self.restore_songs, methods=["POST"], name="restore", dependencies=manage)
        router.add_api_route("/scrape", self.scrape_songs, methods=["POST"], status_code=202, name="scrape", dependencies=manage)
        router.add_api_route("/redownload", self.queue_redownload, methods=["POST"], status_code=202, name="redownload",
                             dependencies=manage)
        router.add_api_route("/candidates", self.find_song_candidates, methods=["QUERY"], name="candidates",
                             dependencies=manage)
        router.add_api_route("/pick", self.pick_song_candidate, methods=["POST"], status_code=202, name="pick",
                             dependencies=manage)
        router.add_api_route("/found", self.list_found_songs, methods=["QUERY"], name="found", dependencies=manage)
        router.add_api_route("/cut", self.cut_song_file, methods=["POST"], status_code=204, name="cut", dependencies=manage)
        router.add_api_route("/retag", self.retag_songs, methods=["POST"], status_code=202, name="retag",
                             dependencies=[Depends(require_permission(Permission.SETTINGS_MANAGE))])
        router.add_api_route("/{id}/file", self.stream_song_file, methods=["GET"], name="file", dependencies=view)
        router.add_api_route("/download/prepare", self.prepare_song_download, methods=["QUERY"], name="prepare_download",
                             dependencies=view)
        router.add_api_route("/download", self.download_song_files, methods=["GET"], name="download", dependencies=view)
        return router
