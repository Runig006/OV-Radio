from datetime import datetime
from decimal import Decimal
from enum import IntEnum
from typing import Any

from sqlalchemy import CHAR, JSON, BigInteger, DateTime, Double, Numeric, SmallInteger, String, Text
from sqlalchemy.orm import Mapped, mapped_column, relationship, validates

from ov_radio.casts.catalog_path import CatalogPath, validate_ref
from ov_radio.casts.searchable import fold_for_search
from ov_radio.config import get_settings
from ov_radio.database.base import Entity
from ov_radio.database.searchable_aliases import SearchableAliases
from ov_radio.models.album import Album
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.genre_song import GenreSong
from ov_radio.models.song_external_id import SongExternalId


class FileStatus(IntEnum):
    # File staged in temp, waiting for the worker to place it
    PENDING = 1
    # Download in progress, no file yet
    DOWNLOADING = 2
    # In the catalog
    PLACED = 3
    # In the catalog, but saved with changes its file does not have yet (tags, path): the placement worker writes them and
    # leaves it PLACED. Set in the transaction of the change, so a restart finds it
    ALTERED = 4
    FAILED = 5
    # Was placed but the file is gone
    MISSING = 6
    # A new download was asked for: the file it has, if any, stays until the new one is placed; a song a finder saved has none yet
    REQUESTED = 7


# The statuses of a song whose file is in the catalog: it can be played, downloaded and cut
CATALOG_FILE_STATUSES = (FileStatus.PLACED, FileStatus.ALTERED)


class InfoStatus(IntEnum):
    PENDING = 1
    TAGGED = 2
    FAILED = 3
    # Looked for, but it is not clear what it is; module_comments says why
    UNSURE = 4


class SongOrigin(IntEnum):
    UPLOAD = 1
    PLAYLIST_SYNC = 2
    SINGLE_DOWNLOAD = 3


class Song(SearchableAliases, Entity):
    __tablename__ = "songs"

    # Title and searchable variant, filled whenever title is set
    title: Mapped[str] = mapped_column(String(255))
    title_searchable: Mapped[str] = mapped_column(String(255), index=True)

    # Other titles it goes by, e.g. the one of a song merged into it, and their searchable variant, filled by
    # SearchableAliases
    aliases: Mapped[list[str]] = mapped_column(JSON, default=list)
    aliases_searchable: Mapped[str] = mapped_column(Text, default="")

    file: Mapped[str | None] = mapped_column(CatalogPath())
    md5: Mapped[str | None] = mapped_column(CHAR(32))

    cover: Mapped[str | None] = mapped_column(CatalogPath())

    file_status: Mapped[int] = mapped_column(SmallInteger)

    info_status: Mapped[int] = mapped_column(SmallInteger)
    # What an unsure downloader believes of the song (artists, album...), for meta to check
    info_hint: Mapped[dict[str, Any] | None] = mapped_column(JSON)
    # What each meta module tells of the song, by module name
    module_comments: Mapped[dict[str, Any] | None] = mapped_column(JSON)

    origin: Mapped[int] = mapped_column(SmallInteger)
    variant: Mapped[str | None] = mapped_column(String(20))

    # Music info, duration in seconds with millisecond precision
    duration: Mapped[float | None] = mapped_column(Double)
    size: Mapped[int | None] = mapped_column(BigInteger)
    bit_rate: Mapped[int | None]
    sampling_rate: Mapped[int | None]
    channel_count: Mapped[int | None]

    # Replay gain, track only
    replaygain_track_gain: Mapped[Decimal | None] = mapped_column(Numeric(6, 2))
    replaygain_track_peak: Mapped[Decimal | None] = mapped_column(Numeric(9, 6))

    # Expiry and manual delete, UTC; expires_at None keeps it forever
    expires_at: Mapped[datetime | None] = mapped_column(DateTime)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime)
    # The user orders that no metadata module writes into the song; editing the song does not set it
    block_meta: Mapped[bool] = mapped_column(default=False)

    album_songs: Mapped[list[AlbumSong]] = relationship(
        lazy="raise",
        viewonly=True,
        order_by=AlbumSong.id,
    )
    artist_songs: Mapped[list[ArtistSong]] = relationship(
        lazy="raise",
        viewonly=True,
        order_by=ArtistSong.sort,
    )
    genre_songs: Mapped[list[GenreSong]] = relationship(
        lazy="raise",
        viewonly=True,
        order_by=GenreSong.sort,
    )
    external_ids: Mapped[list[SongExternalId]] = relationship(
        lazy="raise",
        viewonly=True,
        order_by=SongExternalId.id,
    )

    @validates("title")
    def fill_title_searchable(self, key: str, value: str) -> str:
        self.title_searchable = fold_for_search(value)
        return value

    @validates("file", "cover")
    def check_ref(self, key: str, value: str | None) -> str | None:
        # File columns hold a full ref of a known storage
        if value is None:
            return None
        return validate_ref(value, get_settings().storage_names())

    # Primary relations, album_songs and artist_songs must be loaded
    def get_primary_album_song(self) -> AlbumSong | None:
        for album_song in self.album_songs:
            if album_song.is_primary:
                return album_song
        return None

    def get_primary_album(self) -> Album | None:
        album_song = self.get_primary_album_song()
        if album_song is None:
            return None
        return album_song.album

    # The cover shown for the song: its own, else the one of its primary album
    def get_cover_ref(self) -> str | None:
        if self.cover is not None:
            return self.cover
        album = self.get_primary_album()
        if album is None:
            return None
        return album.cover

    def get_primary_artist(self) -> Artist | None:
        for artist_song in self.artist_songs:
            if artist_song.is_primary:
                return artist_song.artist
        return None
