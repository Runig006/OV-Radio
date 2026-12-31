from typing import Any

from fastapi import APIRouter, Body, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.controllers.auth import current_user, require_permission
from ov_radio.controllers.http.base.basic_crud_controller import MAXIMUM_PAGE_SIZE, check_page_size
from ov_radio.controllers.http.base.shared_crud_controller import SharedCrudController
from ov_radio.database.base import Entity
from ov_radio.database.sessions import get_session
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.radio import (
    MAX_AUTO_DISCOVER_BELOW,
    MAX_DISCOVER_COUNT,
    MIN_AUTO_DISCOVER_BELOW,
    MIN_DISCOVER_COUNT,
    AutoDiscoverAccount,
    RadioMode,
)
from ov_radio.models.radio_song import RadioSongOrigin
from ov_radio.models.user import Permission, User
from ov_radio.models.work import WorkType
from ov_radio.modules.accounts.account_scope import AccountScope
from ov_radio.modules.module import Module
from ov_radio.modules.module_capability import ModuleCapability
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.modules.pipelines.payloads.radio_source_payload import RadioSourcePayload
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.genre_service import GenreService
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.crud.radio_service import RadioService
from ov_radio.services.crud.shared_crud_service import SharedCrudService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService
from ov_radio.services.radios.radio_auto_discover import get_radio_auto_discover
from ov_radio.services.radios.radio_player import get_radio_player
from ov_radio.workers.pipelines.discover_worker import get_discover_worker
from ov_radio.workers.pipelines.download_worker import get_download_worker

# The service of each kind of group a radio can be made from
GROUP_SERVICES = {
    "artists": ArtistService,
    "albums": AlbumService,
    "genres": GenreService,
}


def check_discover_count(count: int) -> None:
    if count < MIN_DISCOVER_COUNT or count > MAX_DISCOVER_COUNT:
        raise InvalidInputError(f"The songs of a discover are from {MIN_DISCOVER_COUNT} to {MAX_DISCOVER_COUNT}")


def check_suggest_module(name: str) -> None:
    # Any loaded module that suggests may be kept in a radio, also while it is off: the discover is what refuses it then
    if get_module_registry().find_module_with(name, ModuleCapability.SUGGEST) is None:
        raise InvalidInputError(f"{name} is not a module that suggests songs")


class RadioController(SharedCrudController):
    PREFIX: str = "radios"
    SERVICE_CLASS: type[SharedCrudService] = RadioService
    USERS_KEY: str = "radio_users"

    # Every route only asks for a user that sees the library: what each one may do with a radio is decided by who it is
    # shared with, and bringing songs into one (a source or the autodiscover) needs LIBRARY_ADD besides being an editor.
    # The mode is changed by its own routes, public and party_token are never saved
    VIEW_PERMISSION: Permission = Permission.LIBRARY_VIEW
    MANAGE_PERMISSION: Permission = Permission.LIBRARY_VIEW

    SAVE_FIELDS: frozenset[str] = frozenset({
        "name",
        "users",
    })

    # region Endpoints

    async def list_models(
        self,
        list_filter: dict[str, Any] = Body(default_factory=dict, alias="filter", embed=True),
        page: dict[str, Any] = Body(default_factory=dict, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # Only the radios the user can see, whatever the filters ask for
        check_page_size(page)
        filters = list_filter.get("filters") or {}
        if not isinstance(filters, dict):
            raise InvalidInputError("The filters of a list are an object")
        visible_filter = dict(list_filter)
        visible_filter["filters"] = {**filters, "visible_to_user_id": user.id}
        result = await RadioService(session).list_models(visible_filter, page)
        result["items"] = await self.serialize_radios(session, result["items"], user)
        return result

    async def find_models(
        self,
        ids: list[int] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> list[dict[str, Any]]:
        service = RadioService(session)
        await service.check_can_see(ids, user.id)
        return await self.serialize_radios(session, await service.find_by_ids(ids), user)

    async def save_models(
        self,
        items: list[dict[str, Any]] = Body(),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> list[dict[str, Any]]:
        # A radio is changed by its editors; a new one has its maker as editor
        service = RadioService(session)
        edited_ids = []
        for item in items:
            self.check_save_fields(item)
            if "id" in item:
                edited_ids.append(item["id"])
            else:
                self.add_maker(item, user.id)
        if edited_ids:
            await service.check_can_edit(edited_ids, user.id)
        saved_ids = []
        for radio in await service.save(items):
            saved_ids.append(radio.id)
        return await self.serialize_radios(session, await self.find_in_order(service, saved_ids), user)

    async def create_from_playlist(
        self,
        playlist_id: int = Body(alias="id", embed=True),
        name: str = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # A new radio of the user, with the songs the playlist has now in its order, put there by hand: a copy, the
        # playlist changing later does not change it. Anybody who sees the playlist may make one
        await PlaylistService(session).check_can_see([playlist_id], user.id)
        song_ids = await PlaylistService(session).find_song_ids(playlist_id)
        return await self.create_radio_with_songs(session, user, name, song_ids)

    async def create_from_group(
        self,
        kind: str = Body(embed=True),
        group_id: int = Body(alias="id", embed=True),
        name: str = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # A new radio of the user with the songs an artist, an album or a genre has now, put there by hand: an album in its
        # tracklist, an artist or a genre album by album from the oldest. Whoever sees the library may make one
        service_class = GROUP_SERVICES.get(kind)
        if service_class is None:
            raise InvalidInputError(f"'{kind}' is not a kind of group")
        if not await service_class(session).find_by_ids([group_id]):
            raise NotFoundError(f"The {kind} {group_id} does not exist")
        song_ids = await SongService(session).find_group_song_ids(kind, group_id)
        return await self.create_radio_with_songs(session, user, name, song_ids)

    async def create_radio_with_songs(self, session: AsyncSession, user: User, name: str, song_ids: list[int]) -> dict[str, Any]:
        # A copy: the songs go in once, by hand, and what they came from changing later does not change the radio
        item = {
            "name": name,
        }
        self.add_maker(item, user.id)
        service = RadioService(session)
        radio = (await service.save([item]))[0]
        if song_ids:
            await service.add_songs(radio.id, song_ids, RadioSongOrigin.HAND)
        return (await self.serialize_radios(session, await service.find_by_ids([radio.id]), user))[0]

    async def delete_models(
        self,
        ids: list[int] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> None:
        service = RadioService(session)
        await service.check_can_edit(ids, user.id)
        await service.delete(ids)
        get_radio_player().drop_radios(ids)

    async def change_mode(
        self,
        radio_id: int = Body(alias="id", embed=True),
        mode: RadioMode = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # Private, public or party, for the editors only. A party keeps the token it has; leaving it kills its link
        service = RadioService(session)
        await service.check_can_edit([radio_id], user.id)
        await service.change_mode(radio_id, mode)
        return (await self.serialize_radios(session, await service.find_by_ids([radio_id]), user))[0]

    async def renew_party_token(
        self,
        radio_id: int = Body(alias="id", embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # A new link for the party; the old one dies at once
        service = RadioService(session)
        await service.check_can_edit([radio_id], user.id)
        await service.renew_party_token(radio_id)
        return (await self.serialize_radios(session, await service.find_by_ids([radio_id]), user))[0]

    async def scroll_songs(
        self,
        radio_id: int = Body(alias="id", embed=True),
        cursor: str | None = Body(default=None, embed=True),
        limit: int = Body(default=50, ge=1, le=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # The songs in queue order; each one carries radio_origin, how it came in (RadioSongOrigin)
        service = RadioService(session)
        await service.check_can_see([radio_id], user.id)
        rows, next_cursor, total = await service.list_songs(radio_id, cursor, limit)
        items = []
        for song, origin in rows:
            values = self.serialize_model(song)
            values["radio_origin"] = int(origin)
            items.append(values)
        return {
            "items": items,
            "next_cursor": next_cursor,
            "total": total,
        }

    async def add_songs(
        self,
        radio_id: int = Body(alias="id", embed=True),
        song_ids: list[int] = Body(min_length=1, max_length=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, int]:
        service = RadioService(session)
        await service.check_can_edit([radio_id], user.id)
        added = await service.add_songs(radio_id, song_ids, RadioSongOrigin.HAND)
        return {"added": added}

    async def sort_songs(
        self,
        radio_id: int = Body(alias="id", embed=True),
        order: str = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> None:
        # The editors put the queue in another order (random, artist, album, title, arrival); the song that is on goes first
        service = RadioService(session)
        await service.check_can_edit([radio_id], user.id)
        await service.sort_songs(radio_id, order)

    async def remove_songs(
        self,
        radio_id: int = Body(alias="id", embed=True),
        song_ids: list[int] = Body(min_length=1, max_length=MAXIMUM_PAGE_SIZE, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, int]:
        service = RadioService(session)
        await service.check_can_edit([radio_id], user.id)
        removed = await service.remove_songs(radio_id, song_ids)
        await get_radio_player().follow_queue(session, radio_id)
        await get_radio_auto_discover().check_radio(session, radio_id)
        return {"removed": removed}

    async def find_playback(
        self,
        ids: list[int] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> list[dict[str, Any]]:
        # What sounds in each radio now, in the order of the ids; the ones the user sees
        await RadioService(session).check_can_see(ids, user.id)
        return await get_radio_player().find_states(session, ids)

    async def play_radio(
        self,
        radio_id: int = Body(alias="id", embed=True),
        song_id: int | None = Body(default=None, embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # The playback is the same for everybody who has the radio open, so only the editors of the radio control it. Without
        # a song it goes on from where it is; with one, that entry of the queue from the start
        await RadioService(session).check_can_edit([radio_id], user.id)
        return await get_radio_player().play_radio(session, radio_id, song_id)

    async def pause_radio(
        self,
        radio_id: int = Body(alias="id", embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        await RadioService(session).check_can_edit([radio_id], user.id)
        return await get_radio_player().pause_radio(session, radio_id)

    async def seek_radio(
        self,
        radio_id: int = Body(alias="id", embed=True),
        position: float = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        await RadioService(session).check_can_edit([radio_id], user.id)
        return await get_radio_player().seek_radio(session, radio_id, position)

    async def play_next_song(
        self,
        radio_id: int = Body(alias="id", embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        await RadioService(session).check_can_edit([radio_id], user.id)
        return await get_radio_player().play_next(session, radio_id)

    async def play_previous_song(
        self,
        radio_id: int = Body(alias="id", embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        await RadioService(session).check_can_edit([radio_id], user.id)
        return await get_radio_player().play_previous(session, radio_id)

    async def add_source(
        self,
        radio_id: int = Body(alias="id", embed=True),
        type: str = Body(embed=True),
        ref: dict[str, Any] = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # The source is loaded once into the queue, with the accounts of the user that adds it. The modules of the type
        # check the ref first, as for any download, and the same source open for the radio is not queued twice
        await RadioService(session).check_can_edit([radio_id], user.id)
        get_module_registry().check_source_ref(type, ref)
        source = {
            "type": type,
            "ref": ref,
            "options": {},
        }
        return {"queued": await get_download_worker().queue_radio_source(radio_id, source, user.id)}

    async def list_discover_modules(self) -> list[dict[str, Any]]:
        # The running modules a radio can discover with, for its editors to choose one, and whether each one uses the
        # account of a user
        modules = []
        for module in get_module_registry().get_running_modules_with(ModuleCapability.SUGGEST):
            item = {
                "name": module.name,
                "has_user_accounts": self.has_user_accounts(module),
            }
            modules.append(item)
        return modules

    def has_user_accounts(self, module: Module) -> bool:
        for account_class in module.ACCOUNTS:
            if AccountScope.USER in account_class.SCOPES:
                return True
        return False

    async def queue_discover(
        self,
        radio_id: int = Body(alias="id", embed=True),
        count: int = Body(embed=True),
        module_name: str = Body(alias="module", embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # The manual discover adds count songs to the queue, asking that module without the account of any user; its
        # finds and imports use the own accounts of the user who asks. While the radio discovers another is not queued
        await RadioService(session).check_can_edit([radio_id], user.id)
        check_discover_count(count)
        return {"queued": await get_discover_worker().queue_discover(radio_id, count, module_name, None, user.id)}

    async def save_auto_discover(
        self,
        radio_id: int = Body(alias="id", embed=True),
        enabled: bool = Body(embed=True),
        below: int = Body(embed=True),
        count: int = Body(embed=True),
        module_name: str = Body(alias="module", embed=True),
        account: AutoDiscoverAccount = Body(embed=True),
        session: AsyncSession = Depends(get_session),
        user: User = Depends(current_user),
    ) -> dict[str, Any]:
        # The automatic discover of a radio, for its editors: on or off, when it runs, how many songs it adds and the module
        # that suggests them. Whose accounts it uses: the one of the editor who saves (mine), nobody (none) or the ones it had (keep). Switched on, it
        # looks at once whether the queue is short
        service = RadioService(session)
        await service.check_can_edit([radio_id], user.id)
        check_discover_count(count)
        check_suggest_module(module_name)
        if below < MIN_AUTO_DISCOVER_BELOW or below > MAX_AUTO_DISCOVER_BELOW:
            raise InvalidInputError(
                f"The songs ahead that start the automatic discover are from {MIN_AUTO_DISCOVER_BELOW} to {MAX_AUTO_DISCOVER_BELOW}"
            )
        await service.save_auto_discover(radio_id, enabled, below, count, module_name, account, user.id)
        if enabled:
            await get_radio_auto_discover().check_radio(session, radio_id)
        return (await self.serialize_radios(session, await service.find_by_ids([radio_id]), user))[0]

    # endregion

    # region Serialization

    async def serialize_radios(self, session: AsyncSession, models: list[Entity], user: User) -> list[dict[str, Any]]:
        # Each radio says its mode, whether the user may change it, the module it discovers with (the default one until
        # somebody chooses), whether it discovers, with the ghosts of the songs its discover looks for, and whether a
        # source of it is loading. The token of a party goes only to its editors
        radio_ids = []
        for model in models:
            radio_ids.append(model.id)
        discover_states = await get_discover_worker().find_discover_states(session, radio_ids)
        loading_ids = set()
        for work in await WorkService(session).find_open_works_by_radio_ids(WorkType.RADIO_SOURCE, radio_ids):
            loading_ids.add(RadioSourcePayload.from_payload(work.payload).radio_id)
        default_module = get_module_registry().find_default_suggest_name()
        rows = self.serialize_for_user(models, user)
        for index, model in enumerate(models):
            values = rows[index]
            values["mode"] = model.get_mode().value
            if values["auto_discover_module"] is None:
                values["auto_discover_module"] = default_module
            values["is_discovering"] = model.id in discover_states
            values["discover_ghosts"] = self.serialize_ghosts(discover_states.get(model.id, []))
            values["is_loading_source"] = model.id in loading_ids
            discover_user = values.pop("auto_discover_user", None)
            values["auto_discover_user_name"] = None
            if discover_user is not None:
                values["auto_discover_user_name"] = discover_user["name"]
            if not values["can_edit"]:
                del values["party_token"]
        return rows

    def serialize_ghosts(self, hints: list[SongHint]) -> list[dict[str, Any]]:
        # The songs a discover looks for, as its suggest named them, until the songs found take their place
        ghosts = []
        for hint in hints:
            ghost = {
                "title": hint.title,
                "artists": list(hint.artists),
                "album": hint.album,
                "duration": hint.duration,
            }
            ghosts.append(ghost)
        return ghosts

    # endregion

    def build_router(self) -> APIRouter:
        router = super().build_router()
        view = [Depends(require_permission(self.VIEW_PERMISSION))]
        add = [Depends(require_permission(Permission.LIBRARY_ADD))]
        router.add_api_route("/from-playlist", self.create_from_playlist, methods=["POST"], name="from_playlist",
                             dependencies=view)
        router.add_api_route("/from-group", self.create_from_group, methods=["POST"], name="from_group", dependencies=view)
        router.add_api_route("/mode", self.change_mode, methods=["POST"], name="mode", dependencies=view)
        router.add_api_route("/party/renew", self.renew_party_token, methods=["POST"], name="renew_party", dependencies=view)
        router.add_api_route("/songs", self.scroll_songs, methods=["QUERY"], name="songs", dependencies=view)
        router.add_api_route("/songs/add", self.add_songs, methods=["POST"], name="add_songs", dependencies=view)
        router.add_api_route("/songs/sort", self.sort_songs, methods=["POST"], name="sort_songs", dependencies=view)
        router.add_api_route("/songs/remove", self.remove_songs, methods=["DELETE"], name="remove_songs", dependencies=view)
        router.add_api_route("/playback", self.find_playback, methods=["QUERY"], name="playback", dependencies=view)
        router.add_api_route("/playback/play", self.play_radio, methods=["POST"], name="play", dependencies=view)
        router.add_api_route("/playback/pause", self.pause_radio, methods=["POST"], name="pause", dependencies=view)
        router.add_api_route("/playback/seek", self.seek_radio, methods=["POST"], name="seek", dependencies=view)
        router.add_api_route("/playback/next", self.play_next_song, methods=["POST"], name="next", dependencies=view)
        router.add_api_route("/playback/previous", self.play_previous_song, methods=["POST"], name="previous", dependencies=view)
        router.add_api_route("/sources/add", self.add_source, methods=["POST"], status_code=202, name="add_source",
                             dependencies=add)
        router.add_api_route("/discover/modules", self.list_discover_modules, methods=["QUERY"], name="discover_modules",
                             dependencies=add)
        router.add_api_route("/discover", self.queue_discover, methods=["POST"], status_code=202, name="discover",
                             dependencies=add)
        router.add_api_route("/auto-discover", self.save_auto_discover, methods=["POST"], name="auto_discover",
                             dependencies=add)
        return router
