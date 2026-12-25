from typing import Any

import httpx

from ov_radio.casts.searchable import fold_for_search
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_log import LogSeverity, log
from ov_radio.modules.songs.song_hint import SongHint
from ov_radio.services.crud.song_service import SongService

from .clients.deezer_client import DeezerClient
from .clients.deezer_error import DeezerError

# Seconds a call to Deezer may take
TIMEOUT_SECONDS = 30


class DeezerModule(Module):
    # Suggests songs from Deezer: the radio of the artist of each seed. It saves nothing and needs no key

    # region Module

    async def start_module(self) -> None:
        self.client = DeezerClient(httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=True))

    async def stop_module(self) -> None:
        await self.client.close()

    async def suggest_songs(self, seed_ids: list[int], limit: int, context: ModuleContext) -> list[SongHint]:
        # The radio of each seed, one song of each in turn, without the seeds. A seed that fails is logged and the others go
        # on; when every one fails, the suggestion fails
        seeds = []
        for song in await SongService(context.session).find_by_ids(seed_ids):
            seeds.append(SongHint.from_song(song))
        # No transaction stays open while Deezer answers
        await context.session.commit()
        answers = []
        errors = []
        for seed in seeds:
            try:
                answers.append(await self.suggest_after_seed(seed, seeds, limit))
            except (httpx.HTTPError, DeezerError) as error:
                log(LogSeverity.WARNING, f"Deezer failed after {seed.title}: {error}")
                errors.append(str(error))
        if not answers and errors:
            raise RuntimeError("Every suggestion failed: " + "; ".join(errors))
        return self.interleave_answers(answers)[:limit]

    # endregion

    async def suggest_after_seed(self, seed: SongHint, seeds: list[SongHint], limit: int) -> list[SongHint]:
        # The artist of the seed is its first one that Deezer knows by that name in a search of the song; a seed without
        # artist, or one it does not find, has no suggestions
        if not seed.artists:
            log(LogSeverity.INFO, f"{seed.title} has no artist: nothing to suggest after it")
            return []
        artist_id = await self.find_artist_id(seed.artists[0], seed.title)
        if artist_id is None:
            log(LogSeverity.INFO, f"{seed.artists[0]} - {seed.title} is not on Deezer: nothing to suggest after it")
            return []
        hints = []
        for track in await self.client.list_radio_tracks(artist_id, limit + len(seeds)):
            if self.is_seed(seeds, track):
                continue
            hints.append(self.build_wanted_hint(track))
        return hints

    async def find_artist_id(self, artist: str, title: str) -> int | None:
        for track in await self.client.search_tracks(artist, title):
            if fold_for_search(track["artist"]["name"]) == fold_for_search(artist):
                return track["artist"]["id"]
        return None

    def is_seed(self, seeds: list[SongHint], track: dict[str, Any]) -> bool:
        for seed in seeds:
            if not seed.artists:
                continue
            is_same_title = fold_for_search(track["title"]) == fold_for_search(seed.title)
            is_same_artist = fold_for_search(track["artist"]["name"]) == fold_for_search(seed.artists[0])
            if is_same_title and is_same_artist:
                return True
        return False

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

    def build_wanted_hint(self, track: dict[str, Any]) -> SongHint:
        # No external ids: each finder looks for it by its title, artist and duration
        album = None
        if track.get("album"):
            album = track["album"]["title"]
        return SongHint(
            title=track["title"],
            artists=[track["artist"]["name"]],
            album=album,
            duration=track.get("duration"),
        )
