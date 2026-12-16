import asyncio
import shutil
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, ClassVar

from sqlalchemy.ext.asyncio import async_sessionmaker

from ov_radio.memory_models.song_info import SongInfo
from ov_radio.models.song import SongOrigin
from ov_radio.modules.base.authentication_error import AuthenticationError
from ov_radio.modules.base.context import ModuleContext
from ov_radio.modules.base.module_error import ModuleError
from ov_radio.modules.base.not_found_error import NotFoundError
from ov_radio.modules.base.permanent_error import PermanentError
from ov_radio.modules.base.setting_definition import SettingDefinition
from ov_radio.modules.base.temporary_error import TemporaryError
from ov_radio.modules.downloaders.downloader import Downloader
from ov_radio.services.crud.playlist_service import PlaylistService
from ov_radio.services.song_intake import SongIntake

SOURCE_TYPE = "fake"

# A tiny file; the system never looks inside it
FILE_CONTENT = b"OggS" + bytes(60)

# Seconds a blocked sync waits before it gives up, so a broken test never hangs
BLOCK_LIMIT_SECONDS = 20.0


class FakeDownloader(Downloader):
    # Downloader without network for the sync tests. The test gives it the session factory and the work folder
    # and tells it what to do:
    # outcomes: what each sync call does before it works ("ok", "temporary", "temporary_after", "permanent",
    #   "authentication", "not_found", "crash"); an empty list means "ok"
    # before_sync: a coroutine function called with the source before every sync
    # The ref of a source is {"ids": [...]}; a text "fake:<id>" is the ref {"ids": [<id>]}
    TYPE: ClassVar[str] = SOURCE_TYPE
    OPTIONS: ClassVar[list[SettingDefinition]] = [
        SettingDefinition(key="quality", type="string", default="high", choices=["low", "high"]),
        SettingDefinition(key="limit", type="int", default=5, minimum=1, maximum=10),
    ]

    def __init__(self, context: ModuleContext) -> None:
        self.context = context
        self.session_factory: async_sessionmaker | None = None
        self.work_dir: Path | None = None
        self.outcomes: list[str] = []
        self.before_sync: Callable[[dict[str, Any]], Awaitable[None]] | None = None
        self.calls: list[tuple[dict[str, Any], int | None, dict[str, Any]]] = []

    def build_error(self, mode: str) -> ModuleError | None:
        if mode == "temporary":
            return TemporaryError("temporary failure")
        if mode == "temporary_after":
            return TemporaryError("temporary failure, asked to wait", retry_after=5.0)
        if mode == "permanent":
            return PermanentError("permanent failure")
        if mode == "authentication":
            return AuthenticationError("sign-in needed")
        if mode == "not_found":
            return NotFoundError("gone")
        return None

    def parse(self, text: str) -> dict[str, Any] | None:
        # "fake:<id>"
        if not text.startswith("fake:") or len(text) == len("fake:"):
            return None
        return {"ids": [text.removeprefix("fake:")]}

    async def sync(self, source: dict[str, Any], playlist_id: int | None, settings: dict[str, Any]) -> None:
        self.calls.append((source, playlist_id, settings))
        if self.before_sync is not None:
            await asyncio.wait_for(self.before_sync(source), BLOCK_LIMIT_SECONDS)

        # The next outcome of the call
        outcome = self.outcomes.pop(0) if self.outcomes else "ok"
        error = self.build_error(outcome)
        if error is not None:
            raise error
        if outcome == "crash":
            raise RuntimeError("boom")

        # A known song is only found; a new one is written to a file of its own folder and handed to the intake
        if playlist_id is None:
            origin = SongOrigin.SINGLE_DOWNLOAD
        else:
            origin = SongOrigin.PLAYLIST_SYNC
        song_ids: list[int] = []
        for key in source["ref"]["ids"]:
            async with self.session_factory() as session:
                song_id = await SongIntake(session).find(SOURCE_TYPE, key)
            if song_id is None:
                entry_dir = self.work_dir / key
                entry_dir.mkdir(parents=True, exist_ok=True)
                path = entry_dir / f"{key}.opus"
                path.write_bytes(FILE_CONTENT)
                info = SongInfo(title=f"Title {key}", duration=100, raw=f"raw {key}", trust="raw")
                try:
                    async with self.session_factory() as session:
                        song_id = await SongIntake(session).add(SOURCE_TYPE, key, {"id": key}, path, info, origin, self.context.name)
                finally:
                    shutil.rmtree(entry_dir, True)
            song_ids.append(song_id)

        if playlist_id is not None:
            async with self.session_factory() as session:
                await PlaylistService(session).apply_source(playlist_id, source["id"], song_ids, True)
