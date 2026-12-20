from typing import Any

from sqlalchemy import Select, String, cast, func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload, with_expression
from sqlalchemy.sql.elements import ColumnElement

from ov_radio.models.playlist import Playlist
from ov_radio.models.playlist_song import PlaylistSong
from ov_radio.models.song import Song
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

    def build_song_count(self) -> ColumnElement[int]:
        statement = select(func.count(PlaylistSong.id))
        statement = statement.join(Song, Song.id == PlaylistSong.song_id)
        statement = statement.where(PlaylistSong.playlist_id == Playlist.id, Song.deleted_at.is_(None))
        statement = statement.correlate(Playlist)
        return statement.scalar_subquery()

    def build_detail_query(self) -> Select:
        statement = select(Playlist)
        statement = statement.options(selectinload(Playlist.playlist_songs))
        statement = statement.options(with_expression(Playlist.song_count, self.build_song_count()))
        return statement

    def build_scroll_query(self) -> Select:
        # A list does not need the entries, only the count
        statement = select(Playlist)
        statement = statement.options(with_expression(Playlist.song_count, self.build_song_count()))
        return statement

    def build_synced_condition(self) -> ColumnElement[bool]:
        # Sources is a JSON list: a playlist without sources keeps it empty, as JSON null or as NULL
        sources_text = cast(Playlist.sources, String)
        return sources_text.not_in(["[]", "null"])

    def build_word_condition(self, word: str) -> ColumnElement[bool]:
        return Playlist.name_searchable.contains(word, autoescape=True)

    def build_filter_condition(self, name: str, value: Any) -> ColumnElement[bool]:
        if name == "user_id":
            return Playlist.user_id == value
        if name == "not_user_id":
            return Playlist.user_id != value
        if name == "public":
            return Playlist.public.is_(check_bool_filter(name, value))
        if name == "synced":
            check_true_filter(name, value)
            return self.build_synced_condition()
        if name == "temporary":
            check_true_filter(name, value)
            return Playlist.expires_at.is_not(None)
        if name == "visible_to_user_id":
            # The playlists of the user and the public ones of everybody
            return or_(Playlist.user_id == value, Playlist.public.is_(True))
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
