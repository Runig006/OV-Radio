from typing import Any

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.album_external_id import AlbumExternalId
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.modules.songs.album_hint import AlbumHint
from ov_radio.modules.songs.song_hint import SongHint

from ..clients.musicbrainz_client import MusicbrainzClient
from ..matching.recording_info import (
    ALBUM_TYPES,
    MUSICBRAINZ_PROVIDER,
    RECORDING_KEY_TYPE,
    VARIOUS_ARTISTS_ID,
    cut_text,
    parse_year,
)

RELEASE_GROUP_KEY_TYPE = "release-group"
ARTIST_KEY_TYPE = "artist"

# Pages of albums read of one artist, at most: an artist with more is cut
MAX_ALBUM_PAGES = 5


def read_credit_names(credit: list[dict[str, Any]] | None) -> list[str]:
    # The artists of a credit by their own names; "Various Artists" is no artist
    names = []
    for credit_item in credit or []:
        artist = credit_item["artist"]
        if artist["id"] == VARIOUS_ARTISTS_ID:
            continue
        names.append(cut_text(artist["name"]))
    return names


def is_own_album(group: dict[str, Any]) -> bool:
    # An album or an EP of its own: a live, a compilation, a soundtrack or a remix has secondary types
    return group.get("primary-type") in ALBUM_TYPES and not group.get("secondary-types")


def read_group_date(group: dict[str, Any]) -> str:
    return group["first-release-date"]


def release_order_key(release: dict[str, Any]) -> tuple[int, str, int, str]:
    # The first release of the album, which is the plain one: the reissues and the deluxe ones come later and have more
    # tracks. The ones without date go last
    date = release.get("date") or ""
    track_count = 0
    for medium in release.get("media") or []:
        track_count += len(medium.get("tracks") or [])
    return (0 if date else 1, date, track_count, release["id"])


class DiscographyReader:
    # The albums of an artist and the songs of an album, as MusicBrainz knows them

    def __init__(self, client: MusicbrainzClient, module_name: str) -> None:
        self.client = client
        self.module_name = module_name

    async def find_artist_id(self, name: str) -> str | None:
        # The artist of that very name, only when MusicBrainz has one: two of the same name are not told apart by it
        folded = fold_for_search(name)
        same_ids = []
        for artist in await self.client.search_artists(name):
            if fold_for_search(artist["name"]) == folded:
                same_ids.append(artist["id"])
        if len(same_ids) != 1:
            return None
        return same_ids[0]

    async def list_artist_albums(self, artist_id: str) -> list[AlbumHint]:
        # Its albums and EPs of its own, the newest first; the ones without date go last
        groups = []
        offset = 0
        for _ in range(MAX_ALBUM_PAGES):
            answer = await self.client.browse_album_groups(artist_id, offset)
            page = answer["release-groups"]
            groups.extend(page)
            offset += len(page)
            if not page or offset >= answer["release-group-count"]:
                break
        dated_groups = []
        undated_groups = []
        for group in groups:
            if not is_own_album(group):
                continue
            if group.get("first-release-date"):
                dated_groups.append(group)
            else:
                undated_groups.append(group)
        dated_groups.sort(key=read_group_date, reverse=True)
        albums = []
        for group in dated_groups + undated_groups:
            albums.append(self.build_album(group))
        return albums

    def build_album(self, group: dict[str, Any]) -> AlbumHint:
        external_id = AlbumExternalId(
            provider=MUSICBRAINZ_PROVIDER,
            key_type=RELEASE_GROUP_KEY_TYPE,
            external_id=group["id"],
            source=self.module_name,
        )
        return AlbumHint(
            title=cut_text(group["title"]),
            artists=read_credit_names(group.get("artist-credit")),
            year=parse_year(group.get("first-release-date")),
            external_ids=[external_id],
        )

    async def find_release_group_id(self, album: AlbumHint) -> str | None:
        # Its own id, else the first album or EP of that very name and of its artists
        own_id = album.find_external_id(MUSICBRAINZ_PROVIDER, RELEASE_GROUP_KEY_TYPE)
        if own_id is not None:
            return own_id
        folded = fold_for_search(album.title)
        for group in await self.client.search_release_groups(album.title, album.artists):
            if fold_for_search(group["title"]) == folded and group.get("primary-type") in ALBUM_TYPES:
                return group["id"]
        return None

    async def list_album_songs(self, album: AlbumHint) -> list[SongHint]:
        # The tracks of its first official release in their order, disc after disc, each recording once
        release_group_id = await self.find_release_group_id(album)
        if release_group_id is None:
            return []
        releases = await self.client.browse_official_releases(release_group_id)
        if not releases:
            return []
        release = min(releases, key=release_order_key)
        songs = []
        seen_ids = set()
        for medium in release.get("media") or []:
            for track in medium.get("tracks") or []:
                recording = track.get("recording")
                if not recording or recording["id"] in seen_ids:
                    continue
                seen_ids.add(recording["id"])
                songs.append(self.build_song(album, release, track, recording))
        return songs

    def build_song(self, album: AlbumHint, release: dict[str, Any], track: dict[str, Any],
                   recording: dict[str, Any]) -> SongHint:
        artists = read_credit_names(track.get("artist-credit"))
        if not artists:
            artists = read_credit_names(recording.get("artist-credit"))
        if not artists:
            artists = list(album.artists)
        length = track.get("length") or recording.get("length")
        duration = None
        if length:
            duration = round(length / 1000)
        external_id = SongExternalId(
            provider=MUSICBRAINZ_PROVIDER,
            key_type=RECORDING_KEY_TYPE,
            external_id=recording["id"],
            source=self.module_name,
        )
        return SongHint(
            title=cut_text(track.get("title") or recording["title"]),
            artists=artists,
            album=album.title,
            release_date=release.get("date") or None,
            duration=duration,
            external_ids=[external_id],
        )
