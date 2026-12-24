from typing import Any

from fastapi import APIRouter, Body, Depends, Query, Request
from fastapi.responses import Response
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import current_user, require_permission
from ov_radio.controllers.http.base.basic_crud_controller import MAXIMUM_PAGE_SIZE
from ov_radio.controllers.http.base.mergeable_crud_controller import MergeableCrudController
from ov_radio.database import get_session
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.song import CATALOG_FILE_STATUSES, FileStatus, Song
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.user import Permission, User
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.songs import song_candidates, song_finder
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.song_service import SongService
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
        running_modules = registry.get_running_modules_with(ModuleCapability.SONG_DOWNLOAD)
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
        for module in get_module_registry().get_running_modules_with(ModuleCapability.META):
            running_names.append(module.name)
        if not running_names:
            raise InvalidInputError("No module looks for the metadata of songs")

        # Empty modules: every running meta module runs; the songs themselves are left as they are
        for name in modules:
            if name not in running_names:
                raise InvalidInputError(f"{name} is not a running meta module")
        await get_meta_worker().queue_songs(ids, modules, user.id)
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
        user: User = Depends(current_user),
    ) -> dict[str, int]:
        await song_candidates.pick_song_candidate(session, id, module, provider, key_type, external_id, user.id)
        return {"queued": 1}

    # endregion

    # region Found

    # The search by hand of a song the user wants, in every module that finds songs: the ones of the library and the ones
    # of the internet, which are not saved until the user adds one

    async def list_found_songs(
        self,
        title: str = Body(embed=True),
        artists: list[str] = Body(embed=True),
        duration: int | None = Body(default=None, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        hint = SongHint(
            title=title,
            artists=artists,
        )
        wanted = Song(
            title=title,
            duration=duration,
            info_hint=hint.to_info_hint(),
            external_ids=[],
        )
        results = []
        for answer in await song_finder.list_found_songs(session, wanted, user.id):
            if "error" in answer:
                results.append(answer)
                continue
            result = {
                "module": answer["module"],
                "songs": self.serialize_found_songs(answer["songs"]),
            }
            results.append(result)
        return {
            "results": results,
        }

    async def add_found_song(
        self,
        module: str = Body(embed=True),
        song: dict[str, Any] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        external_ids = []
        for item in song["external_ids"]:
            external_id = SongExternalId(
                provider=item["provider"],
                key_type=item["key_type"],
                external_id=item["external_id"],
            )
            external_ids.append(external_id)
        hint = SongHint(
            title=song["title"],
            artists=song["artists"],
            album=song.get("album"),
        )
        found = Song(
            id=song.get("id"),
            title=song["title"],
            duration=song["duration"],
            info_hint=hint.to_info_hint(),
            external_ids=external_ids,
        )
        added = await song_finder.add_found_song(session, module, found, user.id)
        return {
            "id": added.id,
            "title": added.title,
            "file_status": added.file_status,
        }

    def serialize_found_songs(self, songs: list[Song]) -> list[dict[str, Any]]:
        result = []
        for song in songs:
            result.append(self.serialize_found_song(song))
        return result

    def serialize_found_song(self, song: Song) -> dict[str, Any]:
        # A song of the library has its artists and album; one that is not saved has them in its hint
        external_ids = []
        for external_id in song.external_ids:
            item = {
                "provider": external_id.provider,
                "key_type": external_id.key_type,
                "external_id": external_id.external_id,
            }
            external_ids.append(item)
        if song.id is None:
            hint = SongHint.from_info_hint(song.info_hint)
            artists = hint.artists
            album = hint.album
            file_status = None
        else:
            artists = []
            for artist_song in song.artist_songs:
                artists.append(artist_song.artist.name)
            album = None
            primary_album = song.get_primary_album()
            if primary_album is not None:
                album = primary_album.name
            file_status = song.file_status
        return {
            "id": song.id,
            "title": song.title,
            "artists": artists,
            "album": album,
            "duration": song.duration,
            "file_status": file_status,
            "deleted": song.deleted_at is not None,
            "external_ids": external_ids,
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
        running_modules = registry.get_running_modules_with(ModuleCapability.SONG_DOWNLOAD)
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
        router.add_api_route("/restore", self.restore_songs, methods=["POST"], name="restore", dependencies=manage)
        router.add_api_route("/scrape", self.scrape_songs, methods=["POST"], status_code=202, name="scrape", dependencies=manage)
        router.add_api_route("/redownload", self.queue_redownload, methods=["POST"], status_code=202, name="redownload",
                             dependencies=manage)
        router.add_api_route("/candidates", self.find_song_candidates, methods=["QUERY"], name="candidates",
                             dependencies=manage)
        router.add_api_route("/pick", self.pick_song_candidate, methods=["POST"], status_code=202, name="pick",
                             dependencies=manage)
        router.add_api_route("/found", self.list_found_songs, methods=["QUERY"], name="found", dependencies=manage)
        router.add_api_route("/found/add", self.add_found_song, methods=["POST"], name="found_add", dependencies=manage)
        router.add_api_route("/cut", self.cut_song_file, methods=["POST"], status_code=204, name="cut", dependencies=manage)
        router.add_api_route("/retag", self.retag_songs, methods=["POST"], status_code=202, name="retag",
                             dependencies=[Depends(require_permission(Permission.USERS_MANAGE))])
        router.add_api_route("/{id}/file", self.stream_song_file, methods=["GET"], name="file", dependencies=view)
        router.add_api_route("/download", self.download_song_files, methods=["GET"], name="download", dependencies=view)
        return router
