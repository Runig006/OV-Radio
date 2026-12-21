from typing import Any

from sqlalchemy import Select, String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, with_expression
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.playlist import Playlist
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.playlist_user import PlaylistUser
from ov_radio.models.song import Song
from ov_radio.models.user import User
from ov_radio.repositories.basic_repository import BasicRepository, check_bool_filter, check_true_filter


class PlaylistRepository(BasicRepository):
    def __init__(self, session: AsyncSession):
        super().__init__(session=session, model=Playlist)

    async def scroll_entries(self, playlist_id: int, cursor: str | None, limit: int) -> tuple[list[PlaylistSong], str | None, int]:
        # The entries of the playlist whose song is not deleted, in playlist order; the cursor of the next ones and the total
        conditions = [PlaylistSong.playlist_id == playlist_id, Song.deleted_at.is_(None)]

        count_statement = select(func.count())
        count_statement = count_statement.select_from(PlaylistSong)
        count_statement = count_statement.join(Song, Song.id == PlaylistSong.song_id)
        count_statement = count_statement.where(*conditions)
        total = await self.session.scalar(count_statement)

        statement = select(PlaylistSong)
        statement = statement.join(Song, Song.id == PlaylistSong.song_id)
        statement = statement.where(*conditions)
        if cursor is not None:
            statement = statement.where(self.build_cursor_condition(cursor, PlaylistSong.sort, "asc", PlaylistSong.id))
        statement = statement.order_by(PlaylistSong.sort.asc(), PlaylistSong.id.asc())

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

    async def find_present_song_ids(self, playlist_id: int, song_ids: list[int]) -> set[int]:
        # The ones of those songs the playlist has already
        statement = select(PlaylistSong.song_id)
        statement = statement.where(PlaylistSong.playlist_id == playlist_id, PlaylistSong.song_id.in_(song_ids))
        result = await self.session.scalars(statement)
        return set(result.all())

    async def find_next_sort(self, playlist_id: int) -> int:
        # The sort of an entry that goes after every other one
        statement = select(func.max(PlaylistSong.sort))
        statement = statement.where(PlaylistSong.playlist_id == playlist_id)
        last_sort = await self.session.scalar(statement)
        if last_sort is None:
            return 0
        return last_sort + 1

    async def find_entries_of_songs(self, playlist_id: int, song_ids: list[int]) -> list[PlaylistSong]:
        statement = select(PlaylistSong)
        statement = statement.where(PlaylistSong.playlist_id == playlist_id, PlaylistSong.song_id.in_(song_ids))
        statement = statement.order_by(PlaylistSong.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_edit_flags(self, playlist_ids: list[int], user_id: int) -> dict[int, bool]:
        # Of those playlists, the ones shared with the user, and whether the user edits each
        statement = select(PlaylistUser.playlist_id, PlaylistUser.can_edit)
        statement = statement.where(PlaylistUser.playlist_id.in_(playlist_ids), PlaylistUser.user_id == user_id)
        result = await self.session.execute(statement)
        flags = {}
        for playlist_id, can_edit in result.all():
            flags[playlist_id] = can_edit
        return flags

    async def find_ids_shared_with(self, user_ids: list[int]) -> list[int]:
        # The playlists shared with any of the users, to edit or to read
        statement = select(PlaylistUser.playlist_id).distinct()
        statement = statement.where(PlaylistUser.user_id.in_(user_ids))
        statement = statement.order_by(PlaylistUser.playlist_id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_ids_left_without_editor(self, user_ids: list[int]) -> list[int]:
        # The playlists whose editors are all among the users: without them nobody would edit them
        other_editors = select(PlaylistUser.playlist_id)
        other_editors = other_editors.where(PlaylistUser.can_edit.is_(True), PlaylistUser.user_id.not_in(user_ids))

        statement = select(PlaylistUser.playlist_id).distinct()
        statement = statement.where(PlaylistUser.user_id.in_(user_ids), PlaylistUser.can_edit.is_(True))
        statement = statement.where(PlaylistUser.playlist_id.not_in(other_editors))
        statement = statement.order_by(PlaylistUser.playlist_id)
        result = await self.session.scalars(statement)
        return list(result.all())

    async def find_readers_but(self, playlist_ids: list[int], user_ids: list[int]) -> list[PlaylistUser]:
        # The users that only read the playlists, leaving out the given ones
        statement = select(PlaylistUser)
        statement = statement.where(PlaylistUser.playlist_id.in_(playlist_ids), PlaylistUser.can_edit.is_(False))
        statement = statement.where(PlaylistUser.user_id.not_in(user_ids))
        statement = statement.order_by(PlaylistUser.id)
        result = await self.session.scalars(statement)
        return list(result.all())

    def build_users_loader(self) -> Any:
        # The users it is shared with, each with its name
        user_name = select(User.name)
        user_name = user_name.where(User.id == PlaylistUser.user_id)
        user_name = user_name.correlate(PlaylistUser)
        loader = selectinload(Playlist.playlist_users)
        return loader.options(with_expression(PlaylistUser.user_name, user_name.scalar_subquery()))

    def build_shared_ids(self, user_id: Any, can_edit: bool | None) -> Select:
        # The ids of the playlists shared with the user; with can_edit, only the ones the user edits or only reads
        statement = select(PlaylistUser.playlist_id)
        statement = statement.where(PlaylistUser.user_id == user_id)
        if can_edit is not None:
            statement = statement.where(PlaylistUser.can_edit.is_(can_edit))
        return statement

    def build_song_count(self) -> ColumnElement[int]:
        statement = select(func.count(PlaylistSong.id))
        statement = statement.join(Song, Song.id == PlaylistSong.song_id)
        statement = statement.where(PlaylistSong.playlist_id == Playlist.id, Song.deleted_at.is_(None))
        statement = statement.correlate(Playlist)
        return statement.scalar_subquery()

    def build_detail_query(self) -> Select:
        statement = select(Playlist)
        statement = statement.options(selectinload(Playlist.playlist_songs))
        statement = statement.options(self.build_users_loader())
        statement = statement.options(with_expression(Playlist.song_count, self.build_song_count()))
        return statement

    def build_scroll_query(self) -> Select:
        # A list does not need the entries, only the count; its users say what each caller may do with it
        statement = select(Playlist)
        statement = statement.options(self.build_users_loader())
        statement = statement.options(with_expression(Playlist.song_count, self.build_song_count()))
        return statement

    def build_synced_condition(self) -> ColumnElement[bool]:
        # Sources is a JSON list: a playlist without sources keeps it empty, as JSON null or as NULL
        sources_text = cast(Playlist.sources, String)
        return sources_text.not_in(["[]", "null"])

    def build_word_condition(self, word: str) -> ColumnElement[bool]:
        return Playlist.name_searchable.contains(word, autoescape=True)

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        if name == "member_id":
            return Playlist.id.in_(self.build_shared_ids(value, None))
        if name == "editor_id":
            return Playlist.id.in_(self.build_shared_ids(value, True))
        if name == "reader_id":
            return Playlist.id.in_(self.build_shared_ids(value, False))
        if name == "not_member_id":
            return Playlist.id.not_in(self.build_shared_ids(value, None))
        if name == "public":
            return Playlist.public.is_(check_bool_filter(name, value))
        if name == "synced":
            check_true_filter(name, value)
            return self.build_synced_condition()
        if name == "visible_to_user_id":
            # The playlists shared with the user and the public ones of everybody
            return or_(Playlist.id.in_(self.build_shared_ids(value, None)), Playlist.public.is_(True))
        if name == "song_id":
            # The playlists that have the song
            statement = select(PlaylistSong.playlist_id)
            statement = statement.where(PlaylistSong.song_id == value)
            return Playlist.id.in_(statement)
        return super().build_filter_condition(name, value)

    def build_sort(self, name: str, filters: dict[str, Any]) -> ColumnElement[Any]:
        if name == "name":
            return Playlist.name_searchable
        return super().build_sort(name, filters)
