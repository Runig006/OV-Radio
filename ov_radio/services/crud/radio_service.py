import secrets
from datetime import datetime, timedelta
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.database.base import Entity, utc_now
from ov_radio.database.sessions import lock_for_save
from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.radio import AutoDiscoverAccount, Radio, RadioMode
from ov_radio.models.radio_song import SEED_ORIGINS, RadioSong
from ov_radio.models.song import Song
from ov_radio.models.work import WorkType
from ov_radio.repositories.radio_repository import RadioRepository
from ov_radio.repositories.song_repository import SongRepository
from ov_radio.services.crud.setting_service import SettingService
from ov_radio.services.crud.shared_crud_service import SharedCrudService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.crud.work_service import WorkService

# Size of the random part of a party token: token_urlsafe turns 32 bytes into 43 characters, 64 fit
PARTY_TOKEN_BYTES = 32

# What a guest is told of a link that is dead and of a song that is not in its queue: the same, so it learns nothing
PARTY_NOT_FOUND = "Not found"

# The orders a queue can be put in, by the song sorts of SongRepository in turn; arrival is the order they came in
QUEUE_ORDERS = {
    "random": ["random"],
    "artist": ["artist", "album", "primary_track"],
    "album": ["year", "album", "primary_track"],
    "title": ["title"],
    "arrival": [],
}

# Entries of a queue given their new sort in one UPDATE
QUEUE_SORT_BATCH_SIZE = 500

# Songs a filter add reads and puts in the queue at a time
FILTER_ADD_BATCH_SIZE = 500


class RadioService(SharedCrudService):
    # users: {"user_id": 2, "can_edit": True}, the whole list of who it is shared with, one editor at least
    RELATION_KEYS = ("users",)
    WS_KIND = "radios"
    NAME = "Radio"

    def __init__(self, session: AsyncSession):
        super().__init__(session=session, repository=RadioRepository(session))
        self.song_repository = SongRepository(session)

    async def find_plain_by_ids(self, ids: list[int]) -> list[Entity]:
        # The rows alone, without their song count
        return await self.repository.find_models_by_ids(ids)

    async def delete(self, ids: list[int]) -> None:
        # The works of the radios go with them, ended or not: their radio_id is only in their payload, and a radio made
        # later can get the id of a deleted one
        work_types = [WorkType.ADD_DISCOVER, WorkType.RADIO_SOURCE]
        await WorkService(self.session).delete_works_by_payload_ids(work_types, "radio_id", ids)
        await super().delete(ids)

    async def list_songs(self, radio_id: int, cursor: str | None, limit: int) -> tuple[list[tuple[Song, int]], str | None, int]:
        # The songs of one stretch of the queue, in queue order, each with the origin of its entry
        await self.check_radio_exists(radio_id)
        entries, next_cursor, total = await self.repository.scroll_entries(radio_id, cursor, limit)
        song_ids = []
        for entry in entries:
            song_ids.append(entry.song_id)
        songs = await self.song_repository.find_detailed_models_by_ids(song_ids)
        songs_by_id = {}
        for song in songs:
            songs_by_id[song.id] = song
        rows = []
        for entry in entries:
            rows.append((songs_by_id[entry.song_id], entry.origin))
        return rows, next_cursor, total

    async def find_song_ids(self, radio_id: int) -> list[int]:
        # Every song of the queue that is not deleted, in queue order: what a playlist made from it gets
        await self.check_radio_exists(radio_id)
        return await self.repository.find_song_ids(radio_id)

    async def count_songs(self, radio_id: int, origins: list[int]) -> int:
        # The songs of the queue that came in by any of the origins
        return await self.repository.count_songs_by_origins(radio_id, origins)

    async def count_songs_ahead(self, radio_id: int) -> int:
        # The songs of the queue after the one the radio is on; the whole queue when no entry is marked
        return await self.repository.count_songs_ahead(radio_id)

    async def find_seed_songs(self, radio_id: int, limit: int) -> list[Song]:
        # Random songs of the queue that the user or a source put there, for the autodiscover to start from
        song_ids = await self.repository.find_random_song_ids_by_origins(radio_id, list(SEED_ORIGINS), limit)
        return await self.song_repository.find_detailed_models_by_ids(song_ids)

    async def find_queue_keys(self, radio_id: int) -> list[tuple[str, str | None]]:
        return await self.repository.find_queue_keys(radio_id)

    async def add_songs(self, radio_id: int, song_ids: list[int], origin: int,
                        new_since: datetime | None = None) -> int:
        # The songs go to the end in the given order. The ones the queue has already, and the repeated ones, are
        # skipped. The lock is held from the read of the last sort to the commit, so two adds to the same radio never
        # share a sort. With new_since the radio brings the songs in by itself (a source, a discover): the radio is
        # looked for before the songs expire, see keep_brought_songs. How many went in
        if new_since is not None:
            await self.check_radio_exists(radio_id)
            song_ids = await self.keep_brought_songs(song_ids, new_since)
        await lock_for_save(self.session, self.repository.model.__tablename__)
        added = await self.add_entries(radio_id, song_ids, origin)
        await self.session.commit()
        if added:
            self.announce_changes([radio_id], [])
        return added

    async def add_songs_by_filter(self, radio_id: int, list_filter: dict[str, Any], origin: int) -> tuple[int, int]:
        # The songs the filter matches go to the end in the order of its sort, read in batches, under one lock and one
        # commit; the ones the queue has already are skipped. How many went in and how many matched
        await lock_for_save(self.session, self.repository.model.__tablename__)
        await self.check_radio_exists(radio_id)
        added = 0
        total = 0
        cursor = None
        while True:
            page = {
                "cursor": cursor,
                "limit": FILTER_ADD_BATCH_SIZE,
            }
            batch = await self.song_repository.list_models(list_filter, page)
            total = batch["total"]
            song_ids = []
            for song in batch["items"]:
                song_ids.append(song.id)
            added += await self.add_entries(radio_id, song_ids, origin)
            cursor = batch["next_cursor"]
            if cursor is None:
                break
        await self.session.commit()
        if added:
            self.announce_changes([radio_id], [])
        return added, total

    async def add_entries(self, radio_id: int, song_ids: list[int], origin: int) -> int:
        # The queue gets the songs that are not in it yet, in the given order. Under the lock of the queues, without commit
        await self.check_radio_exists(radio_id)
        await self.check_songs_exist(song_ids)
        present_ids = await self.repository.find_present_song_ids(radio_id, song_ids)
        sort = await self.repository.find_next_sort(radio_id)
        entries = []
        for song_id in song_ids:
            if song_id in present_ids:
                continue
            present_ids.add(song_id)
            entries.append(RadioSong(radio_id=radio_id, song_id=song_id, sort=sort, origin=origin))
            sort += 1
        await self.repository.add_models(entries)
        return len(entries)

    async def keep_brought_songs(self, song_ids: list[int], new_since: datetime) -> list[int]:
        # The songs gone or in the trash meanwhile stay out. A song made since new_since that no playlist has is
        # temporary: it expires radios.song_hours from now, and one that is temporary already gets its time extended;
        # any other one stays as it is. In one read and one save
        song_service = SongService(self.session)
        playlist_song_ids = await song_service.find_song_ids_in_playlists(song_ids)
        song_hours = await SettingService(self.session).get_value("radios.song_hours")
        expires_at = utc_now() + timedelta(hours=song_hours)
        present_ids = set()
        items = []
        for song in await self.song_repository.find_models_by_ids(song_ids):
            if song.deleted_at is not None:
                continue
            present_ids.add(song.id)
            is_new = song.created_at >= new_since and song.id not in playlist_song_ids
            if not is_new and song.expires_at is None:
                continue
            item = {
                "id": song.id,
                "expires_at": expires_at,
            }
            items.append(item)
        if items:
            await song_service.save(items)
        kept_ids = []
        for song_id in song_ids:
            if song_id in present_ids:
                kept_ids.append(song_id)
        return kept_ids

    async def remove_songs(self, radio_id: int, song_ids: list[int]) -> int:
        # Every entry of those songs leaves the queue and the songs stay in the library; the other entries keep their
        # order. How many entries went out
        await lock_for_save(self.session, self.repository.model.__tablename__)
        await self.check_radio_exists(radio_id)
        entries = await self.repository.find_entries_of_songs(radio_id, song_ids)
        marked_entry = None
        for entry in entries:
            if entry.playing:
                marked_entry = entry
            await self.session.delete(entry)
        await self.session.flush()
        if marked_entry is not None:
            await self.move_marker_off_removed(radio_id, marked_entry)
        await self.session.commit()
        if entries:
            self.announce_changes([radio_id], [])
        return len(entries)

    async def sort_songs(self, radio_id: int, order: str) -> None:
        # The entry the radio is on goes first and every other one after it in that order, the played ones too; the marker
        # stays on its entry. Under the lock of the queues, in batches of updates
        if order not in QUEUE_ORDERS:
            raise InvalidInputError(f"'{order}' is not an order of a queue")
        await lock_for_save(self.session, self.repository.model.__tablename__)
        await self.check_radio_exists(radio_id)
        song_sorts = []
        for name in QUEUE_ORDERS[order]:
            song_sorts.append(self.song_repository.build_sort(name, {}))
        current_id = await self.find_current_entry_id(radio_id)
        entry_ids = await self.repository.find_entry_ids_in_order(radio_id, current_id, song_sorts)
        for start in range(0, len(entry_ids), QUEUE_SORT_BATCH_SIZE):
            await self.repository.save_entry_sorts(entry_ids[start:start + QUEUE_SORT_BATCH_SIZE], start)
        await self.session.commit()
        if entry_ids:
            self.announce_changes([radio_id], [])

    async def find_current_entry_id(self, radio_id: int) -> int | None:
        # The marked entry, or the first one when none is marked; None for an empty queue
        current = await self.repository.find_current_entries([radio_id])
        if radio_id not in current:
            return None
        entries = await self.repository.find_entries_of_songs(radio_id, [current[radio_id][0]])
        return entries[0].id

    async def move_marker_off_removed(self, radio_id: int, removed_entry: RadioSong) -> None:
        # The radio was on an entry that is gone: it goes on at the next one, or at the previous one when that was the
        # last; an empty queue has no marker. The removed entry is flushed already, so the index never sees two
        successor = await self.repository.find_adjacent_entry(radio_id, removed_entry.sort, removed_entry.id, True)
        if successor is None:
            successor = await self.repository.find_adjacent_entry(radio_id, removed_entry.sort, removed_entry.id, False)
        if successor is not None:
            successor.playing = True
            await self.session.flush()

    async def find_current_entries(self, radio_ids: list[int]) -> dict[int, tuple[int, float | None]]:
        # What each radio is on: the song of its marked entry, or of the first one, and its duration. A radio with an empty
        # queue is not in it
        return await self.repository.find_current_entries(radio_ids)

    async def read_playable_duration(self, radio_id: int, song_id: int) -> float:
        # The song is in the queue and it can sound now
        entries = await self.repository.find_entries_of_songs(radio_id, [song_id])
        if not entries:
            raise NotFoundError(f"Song {song_id} is not in the queue of the radio {radio_id}")
        duration = await self.repository.find_playable_duration(radio_id, song_id)
        if duration is None:
            raise InvalidInputError(f"Song {song_id} cannot be played yet")
        return duration

    async def find_adjacent_playable_song(self, radio_id: int, song_id: int, is_next: bool) -> tuple[int, float] | None:
        # The song id and the duration of the playable entry after (or before) the one of that song; None past the end
        entries = await self.repository.find_entries_of_songs(radio_id, [song_id])
        if not entries:
            raise NotFoundError(f"Song {song_id} is not in the queue of the radio {radio_id}")
        return await self.repository.find_adjacent_playable(radio_id, entries[0].sort, entries[0].id, is_next)

    async def find_next_playable_songs(self, current_song_ids: dict[int, int]) -> dict[int, tuple[int, float]]:
        # What follows the song each radio is on: the song and the duration of the next entry that can sound. A radio with
        # none after is not in it
        return await self.repository.find_next_playable_entries(current_song_ids)

    async def move_marker(self, radio_id: int, song_id: int) -> None:
        # The radio goes on at that song: the old marker off and flushed before the new one is on, in one transaction
        await lock_for_save(self.session, self.repository.model.__tablename__)
        entries = await self.repository.find_entries_of_songs(radio_id, [song_id])
        if not entries:
            raise NotFoundError(f"Song {song_id} is not in the queue of the radio {radio_id}")
        marked_entry = await self.repository.find_marked_entry(radio_id)
        if marked_entry is not None:
            marked_entry.playing = False
            await self.session.flush()
        entries[0].playing = True
        await self.session.flush()
        await self.session.commit()

    async def check_radio_exists(self, radio_id: int) -> None:
        if not await self.repository.find_models_by_ids([radio_id]):
            raise NotFoundError(f"Radio {radio_id} does not exist")

    async def check_songs_exist(self, song_ids: list[int]) -> None:
        # A deleted song is not in the library any more: it goes in no queue
        found_ids = set()
        for song in await self.song_repository.find_models_by_ids(song_ids):
            if song.deleted_at is None:
                found_ids.add(song.id)
        missing_ids = []
        for song_id in song_ids:
            if song_id not in found_ids and song_id not in missing_ids:
                missing_ids.append(song_id)
        if missing_ids:
            raise NotFoundError(f"Songs {missing_ids} do not exist")

    async def change_mode(self, radio_id: int, mode: RadioMode) -> None:
        # Public is the flag alone; a party is public with a token, the one it has when it already is a party, else a new
        # one; leaving the party clears the token, so its link dies at once
        radios = await self.find_locked_by_ids([radio_id])
        if not radios:
            raise NotFoundError(f"Radio {radio_id} does not exist")
        radio = radios[0]
        item = {
            "id": radio_id,
            "public": mode != RadioMode.PRIVATE,
            "party_token": None,
        }
        if mode == RadioMode.PARTY:
            item["party_token"] = radio.party_token or self.make_party_token()
        await self.save([item])

    async def save_auto_discover(self, radio_id: int, enabled: bool, below: int, count: int, module_name: str,
                                 account: AutoDiscoverAccount, user_id: int) -> None:
        # The automatic discover as the editor left it; the account is the user who saves, nobody, or the one it had
        radios = await self.find_locked_by_ids([radio_id])
        if not radios:
            raise NotFoundError(f"Radio {radio_id} does not exist")
        item = {
            "id": radio_id,
            "auto_discover": enabled,
            "auto_discover_below": below,
            "auto_discover_count": count,
            "auto_discover_module": module_name,
        }
        if account == AutoDiscoverAccount.MINE:
            item["auto_discover_user_id"] = user_id
        elif account == AutoDiscoverAccount.NONE:
            item["auto_discover_user_id"] = None
        await self.save([item])

        # The radio was loaded with the user of the account the save may have changed: it is read again the next time
        self.session.expire(radios[0])

    async def renew_party_token(self, radio_id: int) -> None:
        # The old link dies; only a party has a link to renew
        radios = await self.find_locked_by_ids([radio_id])
        if not radios:
            raise NotFoundError(f"Radio {radio_id} does not exist")
        if radios[0].get_mode() != RadioMode.PARTY:
            raise InvalidInputError(f"Radio {radio_id} is not a party")
        item = {
            "id": radio_id,
            "party_token": self.make_party_token(),
        }
        await self.save([item])

    def make_party_token(self) -> str:
        return secrets.token_urlsafe(PARTY_TOKEN_BYTES)

    async def find_party_radio(self, party_token: str) -> Radio:
        # Whoever has the link, without a session; a token that is not a party now is, like any other, a radio that does not exist
        radio = await self.repository.find_by_party_token(party_token)
        if radio is None:
            raise NotFoundError(PARTY_NOT_FOUND)
        return radio

    async def check_party_song(self, radio_id: int, song_id: int) -> None:
        # The song is in the queue and not deleted; any other one is, for the guest, a song that does not exist
        if song_id not in await self.repository.find_queue_song_ids(radio_id, [song_id]):
            raise NotFoundError(PARTY_NOT_FOUND)

    async def pre_save(self, items: list[dict[str, Any]], relations: list[dict[str, Any]]) -> None:
        self.check_new_names(items)
        await self.read_saved_users(items, relations)

    async def post_save(self, models: list[Entity], relations: list[dict[str, Any]]) -> None:
        await self.save_users(models, relations)
