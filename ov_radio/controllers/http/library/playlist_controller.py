from typing import Any

from fastapi import APIRouter, Body, Depends, HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import current_user, require_permission
from ov_radio.controllers.http.base.basic_crud_controller import MAXIMUM_PAGE_SIZE, BasicCrudController, check_page_size
from ov_radio.database import get_session
from ov_radio.errors.forbidden_error import ForbiddenError
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.models.base import Entity, utc_now
from ov_radio.models.user import Permission, User
from ov_radio.models.work import WorkType
from ov_radio.services.crud.basic_crud_service import BasicCrudService
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.workers.pipelines.download_worker import get_download_worker


class PlaylistController(BasicCrudController):
    PREFIX: str = "playlists"
    SERVICE_CLASS: type[BasicCrudService] = PlaylistService

    # Every route only asks for a user that sees the library: what each one may do with a playlist is decided by who it
    # is shared with, making one by PLAYLISTS_CREATE and touching its sources by LIBRARY_ADD
    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_VIEW

    SAVE_FIELDS: frozenset[str] = frozenset({
        "name",
        "public",
        "users",
        "sources",
        "songs",
    })

    # region Endpoints

    async def list_models(
        self,
        list_filter: dict[str, Any] = Body(default_factory=dict, alias="filter", embed=True),
        page: dict[str, Any] = Body(default_factory=dict, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # Only the playlists the user can see, whatever the filters ask for
        check_page_size(page)
        filters = list_filter.get("filters") or {}
        if not isinstance(filters, dict):
            raise InvalidInputError("The filters of a list are an object")
        visible_filter = dict(list_filter)
        visible_filter["filters"] = {**filters, "visible_to_user_id": user.id}
        result = await PlaylistService(session).list_models(visible_filter, page)
        result["items"] = self.serialize_for_user(result["items"], user)
        return result

    async def find_models(
        self,
        ids: list[int] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> list[dict[str, Any]]:
        service = PlaylistService(session)
        await service.check_can_see(ids, user.id)
        return self.serialize_for_user(await service.find_by_ids(ids), user)

    async def save_models(
        self,
        items: list[dict[str, Any]] = Body(),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> list[dict[str, Any]]:
        # A playlist is changed by its editors; a new one needs PLAYLISTS_CREATE and has its maker as editor. A new or
        # changed source brings songs, so it needs LIBRARY_ADD
        service = PlaylistService(session)
        edited_ids = []
        for item in items:
            self.check_save_fields(item)
            if "id" in item:
                edited_ids.append(item["id"])
                continue
            self.check_permission(user, Permission.PLAYLISTS_CREATE)
            self.add_maker(item, user.id)
        if edited_ids:
            await service.check_can_edit(edited_ids, user.id)
        if not user.can(Permission.LIBRARY_ADD) and await service.changes_sources(items):
            self.check_permission(user, Permission.LIBRARY_ADD)

        saved_ids = []
        for playlist in await service.save(items):
            saved_ids.append(playlist.id)
        rows = self.serialize_for_user(await self.find_in_order(service, saved_ids), user)

        # A source that is new gets its sync work at once
        await get_download_worker().seed_saved_playlists(rows)
        return rows

    async def delete_models(
        self,
        ids: list[int] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> None:
        service = PlaylistService(session)
        await service.check_can_edit(ids, user.id)
        await service.delete(ids)

    async def scroll_songs(
        self,
        playlist_id: int = Body(alias="id", embed=True),
        cursor: str | None = Body(default=None, embed=True),
        limit: int = Body(default=50, ge=1, le=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        service = PlaylistService(session)
        await service.check_can_see([playlist_id], user.id)
        songs, next_cursor, total = await service.list_songs(playlist_id, cursor, limit)
        return {"items": self.serialize_models(songs), "next_cursor": next_cursor, "total": total}

    async def add_songs(
        self,
        playlist_id: int = Body(alias="id", embed=True),
        song_ids: list[int] = Body(min_length=1, max_length=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, int]:
        service = PlaylistService(session)
        await service.check_can_edit([playlist_id], user.id)
        added = await service.add_songs(playlist_id, song_ids)
        return {"added": added}

    async def remove_songs(
        self,
        playlist_id: int = Body(alias="id", embed=True),
        song_ids: list[int] = Body(min_length=1, max_length=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, int]:
        service = PlaylistService(session)
        await service.check_can_edit([playlist_id], user.id)
        removed = await service.remove_songs(playlist_id, song_ids)
        return {"removed": removed}

    async def queue_playlist_sync(
        self,
        playlist_id: int = Body(alias="id", embed=True),
        source_id: str | None = Body(default=None, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # Every source of the playlist, or the given one, syncs now
        service = PlaylistService(session)
        await service.check_can_edit([playlist_id], user.id)
        playlists = await service.find_by_ids([playlist_id])

        sources = []
        for source in playlists[0].sources or []:
            if source_id is None or source["id"] == source_id:
                sources.append(source)
        if source_id is not None and not sources:
            raise HTTPException(status_code=404, detail=f"source {source_id} does not exist in playlist {playlist_id}")

        # A source without work gets one, one that has it is moved to now and starts clean: no attempts, no old error
        work_service = WorkService(session)
        now = utc_now()
        items = []
        for source in sources:
            work = await work_service.find_source_work(playlist_id, source["id"])
            if work is None:
                item = {
                    "type": WorkType.SYNC_SOURCE,
                    "playlist_id": playlist_id,
                    "source_id": source["id"],
                    "payload": {},
                    "run_at": now,
                }
            else:
                item = {
                    "id": work.id,
                    "run_at": now,
                    "attempts": 0,
                    "last_error": None,
                }
            items.append(item)
        await work_service.save(items)
        get_download_worker().wake_worker()
        return {"queued": len(items)}

    # endregion

    # region Access

    def check_permission(self, user: User, permission: Permission) -> None:
        if not user.can(permission):
            raise ForbiddenError(f"Missing permission {permission.value}")

    def add_maker(self, item: dict[str, Any], user_id: int) -> None:
        # Who makes a playlist edits it, first of its users, whatever the item said about it
        users = [{"user_id": user_id, "can_edit": True}]
        given = item.get("users") or []
        if not isinstance(given, list):
            raise InvalidInputError("The users of a Playlist are a list")
        for user in given:
            if not isinstance(user, dict) or user.get("user_id") != user_id:
                users.append(user)
        item["users"] = users

    async def find_in_order(self, service: PlaylistService, ids: list[int]) -> list[Entity]:
        # The rows with their users, in the order of the ids
        by_id = {}
        for playlist in await service.find_by_ids(ids):
            by_id[playlist.id] = playlist
        ordered = []
        for playlist_id in ids:
            ordered.append(by_id[playlist_id])
        return ordered

    def serialize_for_user(self, models: list[Entity], user: User) -> list[dict[str, Any]]:
        # Each playlist says whether the user asking may change it: only its editors may
        rows = []
        for model in models:
            values = self.serialize_model(model)
            can_edit = False
            for playlist_user in values.get("playlist_users", []):
                if playlist_user["user_id"] == user.id and playlist_user["can_edit"]:
                    can_edit = True
            values["can_edit"] = can_edit
            rows.append(values)
        return rows

    # endregion

    def build_router(self) -> APIRouter:
        router = super().build_router()
        view = [Depends(require_permission(self.VIEW_PERMISSION))]
        add = [Depends(require_permission(Permission.LIBRARY_ADD))]
        router.add_api_route("/songs", self.scroll_songs, methods=["QUERY"], name="songs", dependencies=view)
        router.add_api_route("/songs/add", self.add_songs, methods=["POST"], name="add_songs", dependencies=view)
        router.add_api_route("/songs/remove", self.remove_songs, methods=["DELETE"], name="remove_songs", dependencies=view)
        router.add_api_route("/sync", self.queue_playlist_sync, methods=["POST"], status_code=202, name="sync", dependencies=add)
        return router
