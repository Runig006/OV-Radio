from typing import Any

from sqlalchemy import Select, and_, func, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased, selectinload, with_expression
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.radio import Radio
from ov_radio.models.radio_song import RadioSong
from ov_radio.models.radio_user import RadioUser
from ov_radio.models.song import Song
from ov_radio.repositories.shared_repository import SharedRepository


class RadioRepository(SharedRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(
            session=session,
            model=Radio,
            users_model=RadioUser,
            users_owner=RadioUser.radio_id,
            users_relation=Radio.radio_users,
        )

    async def find_song_ids(self, radio_id: int) -> list[int]:
        # The songs of the queue that are not deleted, in queue order
        statement = select(RadioSong.song_id)
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id == radio_id, Song.deleted_at.is_(None))
        statement = statement.order_by(RadioSong.sort.asc(), RadioSong.id.asc())
        result = await self.session.scalars(statement)
        return list(result.all())

    async def scroll_entries(self, radio_id: int, cursor: str | None, limit: int) -> tuple[list[RadioSong], str | None, int]:
        # The entries of the queue whose song is not deleted, in queue order; the cursor of the next ones and the total
        conditions = [RadioSong.radio_id == radio_id, Song.deleted_at.is_(None)]

        count_statement = select(func.count())
        count_statement = count_statement.select_from(RadioSong)
        count_statement = count_statement.join(Song, Song.id == RadioSong.song_id)
        count_statement = count_statement.where(*conditions)
        total = await self.session.scalar(count_statement)

        statement = select(RadioSong)
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.where(*conditions)
        if cursor is not None:
            statement = statement.where(self.build_cursor_condition(cursor, RadioSong.sort, "asc", RadioSong.id))
        statement = statement.order_by(RadioSong.sort.asc(), RadioSong.id.asc())

        # One row more than asked says whether there is a next stretch
        statement = statement.limit(limit + 1)
        result = await self.session.scalars(statement)
        rows = list(result.all())
        entries = rows[:limit]
        next_cursor = None
        if len(rows) > limit:
            last_entry = rows[limit - 1]
            next_cursor = self.make_cursor(last_entry.sort, last_entry.id)
        return entries, next_cursor, total

    async def find_present_song_ids(self, radio_id: int, song_ids: list[int]) -> set[int]:
        # The ones of those songs the queue has already
        statement = select(RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id == radio_id, RadioSong.song_id.in_(song_ids))
        result = await self.session.scalars(statement)
        return set(result.all())

    async def find_next_sort(self, radio_id: int) -> int:
        # The sort of an entry that goes after every other one
        statement = select(func.max(RadioSong.sort))
        statement = statement.where(RadioSong.radio_id == radio_id)
        last_sort = await self.session.scalar(statement)
        if last_sort is None:
            return 0
        return last_sort + 1

    async def find_entries_of_songs(self, radio_id: int, song_ids: list[int]) -> list[RadioSong]:
        statement = select(RadioSong)
        statement = statement.where(RadioSong.radio_id == radio_id, RadioSong.song_id.in_(song_ids))
        statement = statement.order_by(RadioSong.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_entry_ids_in_order(self, radio_id: int, first_id: int | None, song_sorts: list[ColumnElement[Any]]) -> list[int]:
        # Every entry of the queue, the ones of deleted songs too: first_id first, the rest by the sorts of their songs,
        # then in the order they came in
        order = []
        if first_id is not None:
            order.append(RadioSong.id != first_id)
        order.extend(song_sorts)
        order.append(RadioSong.id)
        statement = select(RadioSong.id)
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id == radio_id)
        statement = statement.order_by(*order)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def save_entry_sorts(self, entry_ids: list[int], first_sort: int) -> None:
        # The entries take the sorts from first_sort on, in the order given, in one UPDATE
        values = []
        sort = first_sort
        for entry_id in entry_ids:
            entry = {
                "id": entry_id,
                "sort": sort,
            }
            values.append(entry)
            sort += 1
        await self.session.execute(update(RadioSong), values)

    async def count_songs_by_origins(self, radio_id: int, origins: list[int]) -> int:
        # The songs of the queue, deleted ones out, that came in by any of the origins
        statement = select(func.count())
        statement = statement.select_from(RadioSong)
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id == radio_id, RadioSong.origin.in_(origins), Song.deleted_at.is_(None))
        return await self.session.scalar(statement)

    async def find_random_song_ids_by_origins(self, radio_id: int, origins: list[int], limit: int) -> list[int]:
        statement = select(RadioSong.song_id)
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id == radio_id, RadioSong.origin.in_(origins), Song.deleted_at.is_(None))
        statement = statement.order_by(func.random())
        statement = statement.limit(limit)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_queue_keys(self, radio_id: int) -> list[tuple[str, str | None]]:
        # The folded title and the folded name of the first artist (None without one) of every song of the queue
        first_artist = and_(ArtistSong.song_id == Song.id, ArtistSong.sort == 0)
        statement = select(Song.title_searchable, Artist.name_searchable)
        statement = statement.select_from(RadioSong)
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.outerjoin(ArtistSong, first_artist)
        statement = statement.outerjoin(Artist, Artist.id == ArtistSong.artist_id)
        statement = statement.where(RadioSong.radio_id == radio_id, Song.deleted_at.is_(None))
        result = await self.session.execute(statement)
        keys = []
        for title_searchable, artist_searchable in result.all():
            keys.append((title_searchable, artist_searchable))
        return keys

    async def find_by_party_token(self, party_token: str) -> Radio | None:
        # The radio whose party link this is: it has to be public still, a link of a radio that is not a party is dead
        statement = select(Radio)
        statement = statement.options(with_expression(Radio.song_count, self.build_song_count()))
        statement = statement.where(Radio.party_token == party_token, Radio.public.is_(True))
        return await self.session.scalar(statement)

    async def find_queue_song_ids(self, radio_id: int, song_ids: list[int]) -> set[int]:
        # The ones of those songs the queue has and that are not deleted
        statement = select(RadioSong.song_id)
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id == radio_id, RadioSong.song_id.in_(song_ids), Song.deleted_at.is_(None))
        result = await self.session.scalars(statement)
        return set(result.all())

    async def find_marked_entry(self, radio_id: int) -> RadioSong | None:
        statement = select(RadioSong)
        statement = statement.where(RadioSong.radio_id == radio_id, RadioSong.playing.is_(True))
        return await self.session.scalar(statement)

    async def count_songs_ahead(self, radio_id: int) -> int:
        # The songs of the queue, deleted ones out, after the marked entry in queue order; the whole queue when none is marked
        marked_entry = await self.find_marked_entry(radio_id)
        statement = select(func.count())
        statement = statement.select_from(RadioSong)
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id == radio_id, Song.deleted_at.is_(None))
        if marked_entry is not None:
            statement = statement.where(self.build_adjacent_condition(marked_entry.sort, marked_entry.id, True))
        return await self.session.scalar(statement)

    async def find_current_entries(self, radio_ids: list[int]) -> dict[int, tuple[int, float | None]]:
        # Of each radio with a queue, the song its marked entry has and its duration; the first entry of the queue when
        # none is marked. One query for all of them
        first_entry = aliased(RadioSong)
        first_song = aliased(Song)
        first_id = select(first_entry.id)
        first_id = first_id.join(first_song, first_song.id == first_entry.song_id)
        first_id = first_id.where(first_entry.radio_id == RadioSong.radio_id, first_song.deleted_at.is_(None))
        first_id = first_id.order_by(first_entry.sort.asc(), first_entry.id.asc())
        first_id = first_id.limit(1)
        first_id = first_id.correlate(RadioSong)

        statement = select(RadioSong.radio_id, RadioSong.song_id, Song.duration, RadioSong.playing)
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id.in_(radio_ids))
        statement = statement.where(or_(RadioSong.playing.is_(True), RadioSong.id == first_id.scalar_subquery()))
        result = await self.session.execute(statement)
        current = {}
        marked_ids = set()
        for radio_id, song_id, duration, playing in result.all():
            if playing:
                marked_ids.add(radio_id)
                current[radio_id] = (song_id, duration)
            elif radio_id not in marked_ids:
                current[radio_id] = (song_id, duration)
        return current

    async def find_playable_duration(self, radio_id: int, song_id: int) -> float | None:
        statement = select(Song.duration)
        statement = statement.select_from(RadioSong)
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id == radio_id, RadioSong.song_id == song_id, *self.build_playable_conditions())
        return await self.session.scalar(statement)

    async def find_adjacent_playable(self, radio_id: int, sort: int, entry_id: int, is_next: bool) -> tuple[int, float] | None:
        # The song id and the duration of the playable entry that goes after (or before) that position of the queue
        statement = select(RadioSong.song_id, Song.duration)
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id == radio_id, *self.build_playable_conditions())
        statement = statement.where(self.build_adjacent_condition(sort, entry_id, is_next))
        statement = statement.order_by(*self.build_adjacent_order(is_next))
        statement = statement.limit(1)
        result = await self.session.execute(statement)
        row = result.first()
        if row is None:
            return None
        return (row[0], row[1])

    async def find_next_playable_entries(self, current_song_ids: dict[int, int]) -> dict[int, tuple[int, float]]:
        # Of each radio, the song and the duration of the playable entry after the one of the song it is on; a radio with
        # none after is not in it. One query for all of them
        current_entry = aliased(RadioSong)
        next_entry = aliased(RadioSong)
        next_song = aliased(Song)

        next_id = select(RadioSong.id)
        next_id = next_id.join(Song, Song.id == RadioSong.song_id)
        next_id = next_id.where(RadioSong.radio_id == current_entry.radio_id, *self.build_playable_conditions())
        next_id = next_id.where(self.build_adjacent_condition(current_entry.sort, current_entry.id, True))
        next_id = next_id.order_by(*self.build_adjacent_order(True))
        next_id = next_id.limit(1)
        next_id = next_id.correlate(current_entry)

        current_conditions = []
        for radio_id, song_id in current_song_ids.items():
            current_conditions.append(and_(current_entry.radio_id == radio_id, current_entry.song_id == song_id))

        statement = select(current_entry.radio_id, next_entry.song_id, next_song.duration)
        statement = statement.select_from(current_entry)
        statement = statement.join(next_entry, next_entry.id == next_id.scalar_subquery())
        statement = statement.join(next_song, next_song.id == next_entry.song_id)
        statement = statement.where(or_(*current_conditions))
        result = await self.session.execute(statement)
        following = {}
        for radio_id, song_id, duration in result.all():
            following[radio_id] = (song_id, duration)
        return following

    async def find_adjacent_entry(self, radio_id: int, sort: int, entry_id: int, is_next: bool) -> RadioSong | None:
        # The entry of the queue, not deleted song, that goes after (or before) that position
        statement = select(RadioSong)
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id == radio_id, Song.deleted_at.is_(None))
        statement = statement.where(self.build_adjacent_condition(sort, entry_id, is_next))
        statement = statement.order_by(*self.build_adjacent_order(is_next))
        statement = statement.limit(1)
        return await self.session.scalar(statement)

    def build_playable_conditions(self) -> list[ColumnElement[bool]]:
        # A song that sounds: not deleted, with its file, its size and its duration
        return [Song.deleted_at.is_(None), Song.file.is_not(None), Song.size.is_not(None), Song.duration.is_not(None)]

    def build_adjacent_condition(self, sort: int | ColumnElement[int], entry_id: int | ColumnElement[int],
                                 is_next: bool) -> ColumnElement[bool]:
        if is_next:
            return or_(RadioSong.sort > sort, and_(RadioSong.sort == sort, RadioSong.id > entry_id))
        return or_(RadioSong.sort < sort, and_(RadioSong.sort == sort, RadioSong.id < entry_id))

    def build_adjacent_order(self, is_next: bool) -> list[ColumnElement[int]]:
        if is_next:
            return [RadioSong.sort.asc(), RadioSong.id.asc()]
        return [RadioSong.sort.desc(), RadioSong.id.desc()]

    def build_song_count(self) -> ColumnElement[int]:
        statement = select(func.count(RadioSong.id))
        statement = statement.join(Song, Song.id == RadioSong.song_id)
        statement = statement.where(RadioSong.radio_id == Radio.id, Song.deleted_at.is_(None))
        statement = statement.correlate(Radio)
        return statement.scalar_subquery()

    def build_detail_query(self) -> Select:
        statement = select(Radio)
        statement = statement.options(self.build_users_loader())
        statement = statement.options(selectinload(Radio.auto_discover_user))
        statement = statement.options(with_expression(Radio.song_count, self.build_song_count()))
        return statement

    def build_word_condition(self, word: str) -> ColumnElement[bool]:
        return Radio.name_searchable.contains(word, autoescape=True)

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        if name == "name":
            return Radio.name_searchable
        return super().build_sort(name, filters)
