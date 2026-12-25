import asyncio
import time
from collections.abc import Callable
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession
from ytmusicapi import YTMusic
from ytmusicapi.exceptions import YTMusicServerError

from ov_radio.models.song_external_id import SongExternalId
from ov_radio.modules.errors.account_expired_error import AccountExpiredError
from ov_radio.modules.module_log import LogSeverity, log
from ov_radio.modules.songs.found_source import FoundSource
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService

from ..accounts.youtube_account import YoutubeAccount
from .youtube_entry import split_variant
from .youtube_songs import KEY_TYPE, PROVIDER

# Songs a search answers, at most. YTMusic.search takes its limit as a minimum: a search of 10 answers 20, so the list is
# cut here
FOUND_LIMIT = 10

# Seconds between two calls to YouTube Music
SEARCH_INTERVAL_SECONDS = 1

# The type of the videos of YouTube Music whose audio is the official track of the song
MUSIC_VIDEO_TYPE_ATV = "MUSIC_VIDEO_TYPE_ATV"

# How the error of YouTube Music starts when the session of the account is signed out
SIGNED_OUT_ERROR = "Server returned HTTP 401"

# The source type of a video, the one the module downloads
SOURCE_TYPE = "youtube.com"


class YoutubeFinder:
    # Finds on YouTube Music the songs the app wants and the ones it would like after some songs of the library. The calls
    # are spaced for all the finders of the run, one at a time

    search_lock = asyncio.Lock()
    last_search_at = 0.0

    def __init__(self, music: YTMusic, session: AsyncSession, module_name: str) -> None:
        self.music = music
        self.session = session
        self.module_name = module_name

    async def find_song_sources(self, hints: list[SongHint]) -> list[FoundSource]:
        # A wanted song that has its video id is that video, without a search; otherwise the results of the search, in
        # their order
        found_sources = []
        for hint in hints:
            video_id = self.read_video_id(hint)
            if video_id is not None:
                found_sources.append(FoundSource(hint, hint, self.build_source(video_id)))
                continue
            for result in await self.search_results(hint):
                found_sources.append(FoundSource(hint, result, self.build_source(self.read_video_id(result))))
        return found_sources

    async def suggest_songs(self, seed_ids: list[int], limit: int, account: YoutubeAccount | None) -> list[SongHint]:
        # The songs YouTube Music plays after each seed, one of each in turn, in its order and without the seeds. A seed
        # that fails is logged and the others go on; when every one fails, the suggestion fails. With an account the radio
        # is asked with a client built for this call alone and never kept, so the shared one stays without an account
        client = self.music
        if account is not None:
            headers = await account.build_music_headers()
            client = await self.call_music(YTMusic, headers)
        seeds = []
        for song in await SongService(self.session).find_by_ids(seed_ids):
            seeds.append(SongHint.from_song(song))
        # No transaction stays open while YouTube Music answers
        await self.session.commit()
        seed_video_ids = []
        for seed in seeds:
            seed_video_ids.append(self.read_video_id(seed))
        answers = []
        errors = []
        for seed in seeds:
            try:
                answers.append(await self.suggest_after_seed(client, seed, seed_video_ids, limit))
            except AccountExpiredError:
                raise
            except Exception as error:
                log(LogSeverity.WARNING, f"YouTube Music failed after {seed.title}: {error}")
                errors.append(str(error))
        if not answers and errors:
            raise RuntimeError("Every suggestion failed: " + "; ".join(errors))
        return self.interleave_answers(answers)[:limit]

    async def suggest_after_seed(self, client: YTMusic, seed: SongHint, seed_video_ids: list[str | None],
                                 limit: int) -> list[SongHint]:
        # The seed is known by its video id, else by the search, and the first result that is the same song; one it does
        # not find has no suggestions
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
        hints = []
        for item in tracks:
            if item["videoId"] in seed_video_ids:
                continue
            hints.append(self.build_suggested_hint(item))
        return hints

    def interleave_answers(self, answers: list[list[SongHint]]) -> list[SongHint]:
        # One song of each answer in turn, then the next ones
        longest = 0
        for answer in answers:
            longest = max(longest, len(answer))
        hints = []
        for position in range(longest):
            for answer in answers:
                if position < len(answer):
                    hints.append(answer[position])
        return hints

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

    def build_suggested_hint(self, item: dict[str, Any]) -> SongHint:
        # Wanted by its video id, so its find needs no search. A music video too: many songs, as the nightcore ones, are only
        # there as videos, and the search of songs never lists them
        hint = self.build_result_hint(item)
        if item.get("length"):
            hint.duration = self.read_length_seconds(item["length"])
        return hint

    def read_length_seconds(self, length: str) -> int:
        # The length comes as 'm:ss' or 'h:mm:ss'
        seconds = 0
        for part in length.split(":"):
            seconds = seconds * 60 + int(part)
        return seconds

    async def find_matching_result(self, wanted: SongHint) -> SongHint | None:
        for result in await self.search_results(wanted):
            if wanted.is_same_song(result):
                return result
        return None

    async def search_results(self, wanted: SongHint) -> list[SongHint]:
        # The songs of YouTube Music for the first artist and the title, FOUND_LIMIT at most, as hints with their video id
        words = []
        if wanted.artists:
            words.append(wanted.artists[0])
        words.append(wanted.title)
        found = await self.call_music(self.music.search, " ".join(words), filter="songs", limit=FOUND_LIMIT)
        hints = []
        for item in found:
            if not item.get("videoId"):
                continue
            if "videoType" in item and item["videoType"] != MUSIC_VIDEO_TYPE_ATV:
                continue
            hints.append(self.build_result_hint(item))
        return hints[:FOUND_LIMIT]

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

    def build_result_hint(self, item: dict[str, Any]) -> SongHint:
        artists = []
        for artist in item.get("artists") or []:
            artists.append(artist["name"])
        album = None
        if item.get("album"):
            album = item["album"]["name"]
        # The mark of a nightcore, daycore, sped up or slowed one leaves the title, as in the songs of a source
        title, variant = split_variant(item["title"])
        external_id = SongExternalId(
            provider=PROVIDER,
            key_type=KEY_TYPE,
            external_id=item["videoId"],
            source=self.module_name,
        )
        return SongHint(
            title=title,
            artists=artists,
            album=album,
            variant=variant,
            duration=item.get("duration_seconds"),
            external_ids=[external_id],
        )

    def build_source(self, video_id: str) -> dict[str, Any]:
        return {
            "type": SOURCE_TYPE,
            "ref": {
                "video_id": video_id,
            },
        }

    def read_video_id(self, hint: SongHint) -> str | None:
        for external_id in hint.external_ids:
            if external_id.provider == PROVIDER and external_id.key_type == KEY_TYPE:
                return external_id.external_id
        return None
