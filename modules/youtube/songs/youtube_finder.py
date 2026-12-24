import asyncio
import time
from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from ytmusicapi import YTMusic
from ytmusicapi.exceptions import YTMusicServerError

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.modules.errors.account_expired_error import AccountExpiredError
from ov_radio.modules.module_log import LogSeverity, log
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService

from ..accounts.youtube_account import YoutubeAccount
from .youtube_songs import KEY_TYPE, PROVIDER

# Seconds two durations of the same song may differ
DURATION_TOLERANCE_SECONDS = 5

# Songs the search by hand lists, at most. YTMusic.search takes its limit as a minimum: a search of 10 answers 20, so the
# list is cut here
FOUND_LIMIT = 10

# Seconds between two calls to YouTube Music
SEARCH_INTERVAL_SECONDS = 1

# The type of the videos of YouTube Music whose audio is the official track of the song
MUSIC_VIDEO_TYPE_ATV = "MUSIC_VIDEO_TYPE_ATV"

# How the error of YouTube Music starts when the session of the account is signed out
SIGNED_OUT_ERROR = "Server returned HTTP 401"


class YoutubeFinder:
    # Finds on YouTube Music the song the app wants, and saves it REQUESTED for the download. The calls are spaced for all
    # the finders of the run, one at a time

    search_lock = asyncio.Lock()
    last_search_at = 0.0

    def __init__(self, music: YTMusic, session: AsyncSession, module_name: str) -> None:
        self.music = music
        self.session = session
        self.module_name = module_name
        self.song_service = SongService(session)

    async def find_song(self, wanted: Song, expires_at: datetime | None) -> Song | None:
        # A wanted song that has its video id needs no search; otherwise the first result that is the same song. A video
        # whose song is in the trash is never brought back: None. In the chain None asks the next module, and another one
        # could still bring it; that is accepted for now
        video = wanted
        if self.read_video_id(wanted) is None:
            video = await self.find_matching_result(wanted)
        if video is None:
            return None
        video_id = self.read_video_id(video)
        library_song = await self.find_library_song(video_id)
        if library_song is not None and library_song.deleted_at is not None:
            return None
        if library_song is not None:
            return library_song
        return await self.save_requested_song(video, wanted.variant, expires_at)

    async def suggest_songs(self, seed: Song, limit: int, account: YoutubeAccount | None) -> list[Song]:
        # The songs YouTube Music plays after the seed, as wanted songs never saved, in its order and without the seed. The
        # seed is known by its video id, else by the search and match of find_song; one it does not find has no suggestions.
        # With an account the radio is asked with a client built for this call alone and never kept, so the shared one
        # stays without an account
        client = self.music
        if account is not None:
            headers = await account.build_music_headers()
            client = await self.call_music(YTMusic, headers)
        video_id = self.read_video_id(seed)
        if video_id is None:
            video = await self.find_matching_result(seed)
            if video is None:
                log(LogSeverity.INFO, f"{seed.title} is not on YouTube Music: nothing to suggest after it")
                return []
            tracks = await self.list_radio_tracks(client, self.read_video_id(video), limit)
        else:
            tracks = await self.list_radio_tracks(client, video_id, limit)

            # After a music video it plays only music videos: the official track of the seed gives official tracks
            if not self.has_official_tracks(tracks):
                video = await self.find_matching_result(seed)
                if video is not None:
                    tracks = await self.list_radio_tracks(client, self.read_video_id(video), limit)
        songs = []
        for item in tracks:
            songs.append(self.build_suggested_song(item))
        return songs[:limit]

    async def call_account_music(self, function: Callable[..., Any], *arguments: Any, **options: Any) -> Any:
        # A call with the account: an answer that says the session is signed out is a dead account, not a failure
        try:
            return await self.call_music(function, *arguments, **options)
        except YTMusicServerError as error:
            if str(error).startswith(SIGNED_OUT_ERROR):
                raise AccountExpiredError("YouTube says the session is signed out: connect the account again") from None
            raise

    async def list_radio_tracks(self, client: YTMusic, video_id: str, limit: int) -> list[dict[str, Any]]:
        # What YouTube Music plays after a video, without that video
        playlist = await self.call_account_music(client.get_watch_playlist, video_id, radio=True, limit=limit + 1)
        tracks = []
        for item in playlist["tracks"]:
            if item["videoId"] != video_id:
                tracks.append(item)
        return tracks

    def is_official_track(self, item: dict[str, Any]) -> bool:
        return item.get("videoType") == MUSIC_VIDEO_TYPE_ATV

    def has_official_tracks(self, tracks: list[dict[str, Any]]) -> bool:
        for item in tracks:
            if self.is_official_track(item):
                return True
        return False

    def build_suggested_song(self, item: dict[str, Any]) -> Song:
        # Wanted by its video id, so its find needs no search. A music video too: many songs, as the nightcore ones, are only
        # there as videos, and the search of songs never lists them
        song = self.build_result_song(item)
        if item.get("length"):
            song.duration = self.read_length_seconds(item["length"])
        return song

    def read_length_seconds(self, length: str) -> int:
        # The length comes as 'm:ss' or 'h:mm:ss'
        seconds = 0
        for part in length.split(":"):
            seconds = seconds * 60 + int(part)
        return seconds

    async def list_found_songs(self, wanted: Song) -> list[Song]:
        # The results of the search as they are, FOUND_LIMIT at most; the ones the library has come as its songs, the ones in
        # the trash too
        results = await self.search_results(wanted)
        results = results[:FOUND_LIMIT]
        video_ids = []
        for result in results:
            video_ids.append(self.read_video_id(result))
        library_song_by_video_id = await self.find_library_songs(video_ids)
        songs = []
        for result in results:
            video_id = self.read_video_id(result)
            if video_id in library_song_by_video_id:
                songs.append(library_song_by_video_id[video_id])
            else:
                songs.append(result)
        return songs

    async def add_found_song(self, found: Song) -> Song:
        # What the user chose is wanted: no expiry, and a song in the trash is restored
        if found.id is not None:
            songs = await self.song_service.find_by_ids([found.id])
            if not songs:
                raise LookupError(f"Song {found.id} does not exist")
            return await self.restore_if_deleted(songs[0])
        video_id = self.read_video_id(found)
        if video_id is None:
            raise ValueError("The found song has no youtube.com id")
        library_song = await self.find_library_song(video_id)
        if library_song is not None:
            return await self.restore_if_deleted(library_song)
        return await self.save_requested_song(found, found.variant, None)

    async def restore_if_deleted(self, song: Song) -> Song:
        # A song in the trash waits REQUESTED again, the chain queues its download; any other one is as it is
        if song.deleted_at is None:
            return song
        item = {
            "id": song.id,
            "deleted_at": None,
            "file_status": FileStatus.REQUESTED,
            "expires_at": None,
        }
        songs = await self.song_service.save([item])
        return songs[0]

    async def find_matching_result(self, wanted: Song) -> Song | None:
        for result in await self.search_results(wanted):
            if self.matches(wanted, result):
                return result
        return None

    def matches(self, wanted: Song, result: Song) -> bool:
        # The duration known on both sides and the same, the same title and one artist in common; in doubt, not found
        if wanted.duration is None or result.duration is None:
            return False
        if abs(wanted.duration - result.duration) > DURATION_TOLERANCE_SECONDS:
            return False
        if fold_for_search(wanted.title) != fold_for_search(result.title):
            return False
        wanted_artists = []
        for artist in SongHint.from_info_hint(wanted.info_hint).artists:
            wanted_artists.append(fold_for_search(artist))
        for artist in SongHint.from_info_hint(result.info_hint).artists:
            if fold_for_search(artist) in wanted_artists:
                return True
        return False

    async def search_results(self, wanted: Song) -> list[Song]:
        # The songs of YouTube Music for the first artist and the title, as songs never saved
        words = []
        hint = SongHint.from_info_hint(wanted.info_hint)
        if hint.artists:
            words.append(hint.artists[0])
        words.append(wanted.title)
        found = await self.call_music(self.music.search, " ".join(words), filter="songs", limit=FOUND_LIMIT)
        songs = []
        for item in found:
            if not item.get("videoId"):
                continue
            if "videoType" in item and item["videoType"] != MUSIC_VIDEO_TYPE_ATV:
                continue
            songs.append(self.build_result_song(item))
        return songs

    async def call_music(self, function: Callable[..., Any], *arguments: Any, **options: Any) -> Any:
        # YTMusic is synchronous: it runs in a thread, and the calls wait for each other and for the interval
        async with YoutubeFinder.search_lock:
            pause = YoutubeFinder.last_search_at + SEARCH_INTERVAL_SECONDS - time.monotonic()
            if pause > 0:
                await asyncio.sleep(pause)
            try:
                return await asyncio.to_thread(function, *arguments, **options)
            finally:
                YoutubeFinder.last_search_at = time.monotonic()

    def build_result_song(self, item: dict[str, Any]) -> Song:
        artists = []
        for artist in item.get("artists") or []:
            artists.append(artist["name"])
        album = None
        if item.get("album"):
            album = item["album"]["name"]
        hint = SongHint(
            title=item["title"],
            artists=artists,
            album=album,
        )
        external_id = SongExternalId(
            provider=PROVIDER,
            key_type=KEY_TYPE,
            external_id=item["videoId"],
            source=self.module_name,
        )
        return Song(
            title=item["title"],
            duration=item.get("duration_seconds"),
            info_hint=hint.to_info_hint(),
            external_ids=[external_id],
        )

    def read_video_id(self, song: Song) -> str | None:
        for external_id in song.external_ids:
            if external_id.provider == PROVIDER and external_id.key_type == KEY_TYPE:
                return external_id.external_id
        return None

    async def find_library_song(self, video_id: str) -> Song | None:
        songs = await self.find_library_songs([video_id])
        return songs.get(video_id)

    async def find_library_songs(self, video_ids: list[str]) -> dict[str, Song]:
        # The songs of the library that have each video, by video id, the ones in the trash too: their external ids stay
        library_song_by_video_id = {}
        for song in await self.song_service.find_songs_by_external_ids(PROVIDER, KEY_TYPE, video_ids):
            library_song_by_video_id[self.read_video_id(song)] = song
        return library_song_by_video_id

    async def save_requested_song(self, video: Song, variant: str | None, expires_at: datetime | None) -> Song:
        # The song waits REQUESTED, without file, for the download that fills it
        external_id = {
            "provider": PROVIDER,
            "key_type": KEY_TYPE,
            "external_id": self.read_video_id(video),
            "source": self.module_name,
        }
        item = {
            "title": video.title,
            "variant": variant,
            "origin": SongOrigin.SINGLE_DOWNLOAD,
            "file_status": FileStatus.REQUESTED,
            "info_status": InfoStatus.PENDING,
            "info_hint": video.info_hint,
            "duration": video.duration,
            "expires_at": expires_at,
            "external_ids": [external_id],
        }
        songs = await self.song_service.save([item])
        return songs[0]
