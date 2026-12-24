from typing import Any

import httpx

from ov_radio.casts.searchable import fold_for_search
from ov_radio.models.song import Song
from ov_radio.modules.module import Module
from ov_radio.modules.module_call import ModuleCall
from ov_radio.modules.module_log import LogSeverity, log
from ov_radio.modules.songs.song_hint import SongHint

from .clients.deezer_client import DeezerClient

# Seconds a call to Deezer may take
TIMEOUT_SECONDS = 30


class DeezerModule(Module):
    # Suggests songs from Deezer: the radio of the artist of the seed. It saves nothing and needs no key

    # region Module

    async def start_module(self) -> None:
        self.client = DeezerClient(httpx.AsyncClient(timeout=TIMEOUT_SECONDS, follow_redirects=True))

    async def stop_module(self) -> None:
        await self.client.close()

    async def suggest_songs(self, seed: Song, limit: int, call: ModuleCall) -> list[Song]:
        # The artist of the seed is the first one of its hint that Deezer knows by that name in a search of the song; one
        # it does not find has no suggestions
        artists = SongHint.from_info_hint(seed.info_hint).artists
        if not artists:
            log(LogSeverity.INFO, f"{seed.title} has no artist: nothing to suggest after it")
            return []
        artist_id = await self.find_artist_id(artists[0], seed.title)
        if artist_id is None:
            log(LogSeverity.INFO, f"{artists[0]} - {seed.title} is not on Deezer: nothing to suggest after it")
            return []
        songs = []
        for track in await self.client.list_radio_tracks(artist_id, limit + 1):
            if self.is_seed(seed, artists[0], track):
                continue
            songs.append(self.build_wanted_song(track))
        return songs[:limit]

    # endregion

    async def find_artist_id(self, artist: str, title: str) -> int | None:
        for track in await self.client.search_tracks(artist, title):
            if fold_for_search(track["artist"]["name"]) == fold_for_search(artist):
                return track["artist"]["id"]
        return None

    def is_seed(self, seed: Song, artist: str, track: dict[str, Any]) -> bool:
        is_same_title = fold_for_search(track["title"]) == fold_for_search(seed.title)
        is_same_artist = fold_for_search(track["artist"]["name"]) == fold_for_search(artist)
        return is_same_title and is_same_artist

    def build_wanted_song(self, track: dict[str, Any]) -> Song:
        # A temporary song, never saved: no external ids, so each finder looks for it by its title and artist
        album = None
        if track.get("album"):
            album = track["album"]["title"]
        hint = SongHint(
            title=track["title"],
            artists=[track["artist"]["name"]],
            album=album,
        )
        return Song(
            title=track["title"],
            duration=track.get("duration"),
            info_hint=hint.to_info_hint(),
            external_ids=[],
        )
