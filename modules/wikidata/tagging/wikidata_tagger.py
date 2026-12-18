from pathlib import Path
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.artist import Artist
from ov_radio.models.base import Entity
from ov_radio.models.song import Song
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.song_service import SongService

from ..clients.wikidata_client import WikidataClient
from ..clients.wikidata_entry import WikidataEntry
from ..saving.photo_saver import PhotoSaver
from .links_saver import LinksSaver

MUSICBRAINZ_PROVIDER = "musicbrainz.org"
WIKIDATA_PROVIDER = "wikidata.org"
NO_CONTACT_TEXT = "The contact setting is empty: Wikidata asks for a website or an e-mail"


class WikidataTagger:
    # Gives the artists and albums their Wikidata links, the songs without genres their genres, and the artists without
    # a photo one from Wikimedia Commons. It starts from the musicbrainz.org id of the rows and never touches info_status
    def __init__(self, name: str, version: str, work_dir: Path) -> None:
        self.name = name
        self.version = version
        self.work_dir = work_dir

    # region Songs

    async def tag_songs(
        self,
        song_ids: list[int],
        session: AsyncSession,
        settings: dict[str, Any],
    ) -> dict[int, str]:
        songs = await SongService(session).find_meta_songs(song_ids)
        albums = await AlbumService(session).find_by_ids(self.collect_album_ids(songs))
        artists = await ArtistService(session).find_by_ids(self.collect_artist_ids(songs, albums))

        songs_without_genres = self.find_songs_without_genres(songs)
        photo_less_artist_ids = self.collect_photo_less_artist_ids(artists)
        album_mbids_by_id = self.choose_musicbrainz_ids(
            albums,
            self.collect_primary_album_ids(songs_without_genres),
            set(),
        )
        artist_mbids_by_id = self.choose_musicbrainz_ids(
            artists,
            self.collect_first_artist_ids(songs_without_genres),
            photo_less_artist_ids,
        )
        if not album_mbids_by_id and not artist_mbids_by_id:
            return {}
        # No transaction stays open while Wikidata answers
        await session.commit()

        contact = settings["contact"]
        if self.is_blank(contact):
            raise RuntimeError(NO_CONTACT_TEXT)
        async with self.build_http_client(contact) as http_client:
            entries = await self.read_entries(
                list(artist_mbids_by_id.values()),
                list(album_mbids_by_id.values()),
                http_client,
            )
            artist_entries = self.pick_entries(artist_mbids_by_id, entries)
            album_entries = self.pick_entries(album_mbids_by_id, entries)

            saver = LinksSaver(session, self.name)
            await saver.save_links(ArtistService(session), artist_entries)
            await saver.save_links(AlbumService(session), album_entries)
            genre_names_by_song_id = self.build_genre_names(songs_without_genres, album_entries, artist_entries)
            await saver.save_genres(genre_names_by_song_id)

            photo_saver = PhotoSaver(session, http_client, self.work_dir)
            error_by_artist_id = await photo_saver.save_photos(
                self.collect_photo_urls(artist_entries, photo_less_artist_ids),
            )
        error_by_song_id: dict[int, str] = {}
        self.add_song_errors(error_by_song_id, error_by_artist_id, self.collect_song_ids_by_artist_id(songs, albums))
        return error_by_song_id

    def collect_album_ids(self, songs: list[Song]) -> list[int]:
        album_ids: list[int] = []
        for song in songs:
            for link in song.album_songs:
                if link.album_id not in album_ids:
                    album_ids.append(link.album_id)
        return album_ids

    def collect_artist_ids(self, songs: list[Song], albums: list[Entity]) -> list[int]:
        # The artists of the songs and the artists of their albums
        artist_ids: list[int] = []
        for song in songs:
            for link in song.artist_songs:
                if link.artist_id not in artist_ids:
                    artist_ids.append(link.artist_id)
        for album in albums:
            for album_artist in album.album_artists:
                if album_artist.artist_id not in artist_ids:
                    artist_ids.append(album_artist.artist_id)
        return artist_ids

    def collect_song_ids_by_artist_id(self, songs: list[Song], albums: list[Entity]) -> dict[int, list[int]]:
        # The songs of each artist: its own songs and the songs of its albums
        album_by_id: dict[int, Entity] = {}
        for album in albums:
            album_by_id[album.id] = album
        song_ids_by_artist_id: dict[int, list[int]] = {}
        for song in songs:
            for link in song.artist_songs:
                self.add_song_id(song_ids_by_artist_id, link.artist_id, song.id)
            for link in song.album_songs:
                for album_artist in album_by_id[link.album_id].album_artists:
                    self.add_song_id(song_ids_by_artist_id, album_artist.artist_id, song.id)
        return song_ids_by_artist_id

    def add_song_id(self, song_ids_by_artist_id: dict[int, list[int]], artist_id: int, song_id: int) -> None:
        if artist_id not in song_ids_by_artist_id:
            song_ids_by_artist_id[artist_id] = []
        if song_id not in song_ids_by_artist_id[artist_id]:
            song_ids_by_artist_id[artist_id].append(song_id)

    def add_song_errors(
        self,
        error_by_song_id: dict[int, str],
        error_by_artist_id: dict[int, str],
        song_ids_by_artist_id: dict[int, list[int]],
    ) -> None:
        # A song keeps the first error of its artists
        for artist_id in error_by_artist_id:
            for song_id in song_ids_by_artist_id[artist_id]:
                if song_id not in error_by_song_id:
                    error_by_song_id[song_id] = error_by_artist_id[artist_id]

    # endregion

    # region Links

    def choose_musicbrainz_ids(
        self,
        rows: list[Entity],
        genre_row_ids: set[int],
        photo_less_row_ids: set[int],
    ) -> dict[int, str]:
        # The rows with a MusicBrainz id that lack a Wikidata one, the ones that give genres to songs, and the artists
        # that lack a photo
        mbids_by_row_id = {}
        for row in rows:
            mbid = self.find_musicbrainz_id(row)
            if mbid is None:
                continue
            if row.id in genre_row_ids or row.id in photo_less_row_ids or self.find_external_id(row, WIKIDATA_PROVIDER) is None:
                mbids_by_row_id[row.id] = mbid
        return mbids_by_row_id

    def find_musicbrainz_id(self, row: Entity) -> str | None:
        # The MusicBrainz id of the row, read back from its stored id
        stored_id = self.find_external_id(row, MUSICBRAINZ_PROVIDER)
        if stored_id is None:
            return None
        musicbrainz = get_module_registry().find_external_key(MUSICBRAINZ_PROVIDER)
        return musicbrainz.split_external_id(stored_id)["id"]

    def find_external_id(self, row: Entity, provider: str) -> str | None:
        for external_id in row.external_ids:
            if external_id.provider == provider:
                return external_id.external_id
        return None

    async def read_entries(
        self,
        artist_mbids: list[str],
        album_mbids: list[str],
        http_client: httpx.AsyncClient,
    ) -> dict[str, WikidataEntry]:
        # An httpx error is not caught: the pack comes back later and only what is missing is asked again
        return await WikidataClient(http_client).find_entries(artist_mbids, album_mbids)

    def pick_entries(
        self,
        mbids_by_row_id: dict[int, str],
        entries: dict[str, WikidataEntry],
    ) -> dict[int, WikidataEntry]:
        entry_by_row_id = {}
        for row_id, mbid in mbids_by_row_id.items():
            entry = entries.get(mbid)
            if entry is not None:
                entry_by_row_id[row_id] = entry
        return entry_by_row_id

    # endregion

    # region Genres

    def find_songs_without_genres(self, songs: list[Song]) -> list[Song]:
        songs_without_genres = []
        for song in songs:
            if len(song.genre_songs) == 0:
                songs_without_genres.append(song)
        return songs_without_genres

    def collect_primary_album_ids(self, songs: list[Song]) -> set[int]:
        album_ids = set()
        for song in songs:
            album_id = self.find_primary_album_id(song)
            if album_id is not None:
                album_ids.add(album_id)
        return album_ids

    def find_primary_album_id(self, song: Song) -> int | None:
        chosen = None
        for link in song.album_songs:
            if chosen is None or link.is_primary:
                chosen = link
        if chosen is None:
            return None
        return chosen.album_id

    def collect_first_artist_ids(self, songs: list[Song]) -> set[int]:
        artist_ids = set()
        for song in songs:
            artist_id = self.find_first_artist_id(song)
            if artist_id is not None:
                artist_ids.add(artist_id)
        return artist_ids

    def find_first_artist_id(self, song: Song) -> int | None:
        first = None
        for link in song.artist_songs:
            if first is None or link.sort < first.sort:
                first = link
        if first is None:
            return None
        return first.artist_id

    def build_genre_names(
        self,
        songs: list[Song],
        album_entries: dict[int, WikidataEntry],
        artist_entries: dict[int, WikidataEntry],
    ) -> dict[int, list[str]]:
        names_by_song_id = {}
        for song in songs:
            names_by_song_id[song.id] = self.find_genre_names(song, album_entries, artist_entries)
        return names_by_song_id

    def find_genre_names(
        self,
        song: Song,
        album_entries: dict[int, WikidataEntry],
        artist_entries: dict[int, WikidataEntry],
    ) -> list[str]:
        # The genres of the entry of its album, else of its first artist
        album_genres = self.read_genres(album_entries, self.find_primary_album_id(song))
        if album_genres:
            return album_genres
        return self.read_genres(artist_entries, self.find_first_artist_id(song))

    def read_genres(self, entries: dict[int, WikidataEntry], row_id: int | None) -> list[str]:
        if row_id is None or row_id not in entries:
            return []
        return entries[row_id].genres

    # endregion

    # region Photos

    def collect_photo_less_artist_ids(self, artists: list[Artist]) -> set[int]:
        artist_ids = set()
        for artist in artists:
            if artist.image is None:
                artist_ids.add(artist.id)
        return artist_ids

    def collect_photo_urls(
        self,
        artist_entries: dict[int, WikidataEntry],
        photo_less_artist_ids: set[int],
    ) -> dict[int, str]:
        # Only the artists without photo are given one
        url_by_artist_id: dict[int, str] = {}
        for artist_id, entry in artist_entries.items():
            if artist_id not in photo_less_artist_ids:
                continue
            if entry.picture_url is None:
                continue
            url_by_artist_id[artist_id] = entry.picture_url
        return url_by_artist_id

    # endregion

    # region Client

    def build_http_client(self, contact: str) -> httpx.AsyncClient:
        headers = {
            "User-Agent": f"OV-Radio/{self.version} ( {contact} )",
        }
        return httpx.AsyncClient(headers=headers, timeout=30, follow_redirects=True)

    def is_blank(self, contact: str | None) -> bool:
        return contact is None or contact.strip() == ""

    # endregion
