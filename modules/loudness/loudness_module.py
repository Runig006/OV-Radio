from decimal import Decimal

import av
from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.song import FileStatus
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.module_log import LogSeverity, log
from ov_radio.modules.songs.processed_songs import ProcessedSongs
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backend_builder import get_file_service

from .audio.loudness_meter import LoudnessMeter

# ReplayGain 2.0 brings every song to this loudness
REFERENCE_LUFS = -18.0

# The statuses whose song has its file where its ref says
MEASURABLE_STATUSES = (FileStatus.PENDING, FileStatus.PLACED, FileStatus.ALTERED)

# Silence has no loudness to bring anywhere
SILENCE_COMMENT = "The file is silence: it gets no gain"


class LoudnessModule(Module):
    # The ReplayGain of the songs, measured on their files (EBU R128): the players bring every song to the same loudness
    # with it. Only a song without a gain is measured, so the one the user set by hand stays: what gives the song other
    # audio (a download again, a cut) takes its gain out. It tags nothing: the info_status stays the one the other
    # modules gave

    # region Module

    async def process_songs(self, song_ids: list[int], context: ModuleContext) -> ProcessedSongs:
        session = context.session
        songs = await SongService(session).find_meta_songs(song_ids)
        file_by_song_id: dict[int, str] = {}
        for song in songs:
            if song.replaygain_track_gain is not None:
                continue
            if song.file is not None and song.file_status in MEASURABLE_STATUSES:
                file_by_song_id[song.id] = song.file
        # No transaction stays open while FFmpeg reads the files
        await session.commit()

        meter = LoudnessMeter()
        error_by_song_id: dict[int, str] = {}
        for song_id in file_by_song_id:
            try:
                loudness = await self.measure_file(meter, file_by_song_id[song_id])
            except (OSError, ValueError, av.FFmpegError) as error:
                log(LogSeverity.WARNING, f"The loudness of song {song_id} failed: {repr(error)}")
                error_by_song_id[song_id] = repr(error)
                continue
            await self.save_loudness(song_id, loudness, session)
        return ProcessedSongs(failed=error_by_song_id, merged={})

    # endregion

    # region Loudness

    async def measure_file(self, meter: LoudnessMeter, ref: str) -> tuple[float, float] | None:
        file_service = get_file_service()
        name, key = file_service.split_ref(ref)
        async with file_service.backend(name).open_local(key) as local:
            return await meter.measure(local)

    async def save_loudness(self, song_id: int, loudness: tuple[float, float] | None, session: AsyncSession) -> None:
        # The song as it is now: the user may have blocked it, deleted it or set its gain while its file was measured
        service = SongService(session)
        songs = await service.find_locked_by_ids([song_id])
        if not songs or songs[0].deleted_at is not None or songs[0].block_meta:
            await session.commit()
            return
        song = songs[0]
        if song.replaygain_track_gain is not None:
            await session.commit()
            return

        gain: Decimal | None = None
        peak: Decimal | None = None
        comment: str | None = SILENCE_COMMENT
        if loudness is not None:
            integrated, true_peak = loudness
            gain = Decimal(f"{REFERENCE_LUFS - integrated:.2f}")
            peak = Decimal(f"{true_peak:.6f}")
            comment = None
        item = {
            "id": song.id,
            "replaygain_track_gain": gain,
            "replaygain_track_peak": peak,
            "module_comments": self.module_comments.build_module_comments(song, comment),
        }
        await service.save([item])

    # endregion
