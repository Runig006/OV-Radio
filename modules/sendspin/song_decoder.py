import asyncio
from collections.abc import Iterator
from contextlib import AsyncExitStack
from typing import Self

import av
import numpy

from ov_radio.database.sessions import session_factory
from ov_radio.models.song import FileStatus
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backend_builder import get_file_service

# What the module sends to the speakers
SAMPLE_RATE = 48000
CHANNELS = 2
BYTES_PER_FRAME = 4

# 100 ms of audio, a whole number of microseconds, so the timeline of the stream never rounds
BLOCK_FRAMES = 4800

# 20 dB are ten times the amplitude, as in songGain.js of the web player
DECIBELS_PER_DECADE = 20

# A seek lands this many seconds before the wanted frame, so the decoder is warm when the frame comes
SEEK_BACK_SECONDS = 1

# The statuses whose song has its file where its ref says
PLAYABLE_STATUSES = (FileStatus.PENDING, FileStatus.PLACED, FileStatus.ALTERED)


class SongDecoder:
    # The file of a song as blocks of 48000 Hz stereo 16 bit PCM, from a given frame, with the gain of the song applied as
    # the web player does it. It gives exactly round(duration * 48000) frames counted from the start of the song: the file
    # is cut or filled with silence, so the timeline of the radio never drifts. The reading is blocking, so it runs in a
    # thread, one block at a time

    def __init__(self, song_id: int, duration: float) -> None:
        self.song_id = song_id
        self.total_frames = round(duration * SAMPLE_RATE)
        self.exit_stack = AsyncExitStack()

        # The sound of the song: the factor its replay gain multiplies the samples by
        self.gain_factor = 1.0

        # The reading, touched only by the thread that reads
        self.container: av.container.InputContainer | None = None
        self.frame_iterator: Iterator[av.AudioFrame] | None = None
        self.resampler: av.AudioResampler | None = None
        self.pending_arrays: list[numpy.ndarray] = []
        self.pending_frames = 0
        self.start_frame = 0
        self.given_frames = 0
        self.next_frame_index = 0
        self.is_position_known = False
        self.first_pts: int | None = None
        self.is_file_ended = False

    # region Open and close

    async def __aenter__(self) -> Self:
        return self

    async def __aexit__(self, error_type: object, error: object, traceback: object) -> None:
        await self.exit_stack.aclose()

    async def open_song(self, start_frame: int) -> None:
        # The file stays open until the decoder is left, and the reading starts at the frame
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([self.song_id])
        if not songs:
            raise ValueError(f"The song {self.song_id} does not exist")
        song = songs[0]
        if song.file is None or song.file_status not in PLAYABLE_STATUSES:
            raise ValueError(f"The song {self.song_id} has no file to play")
        if song.replaygain_track_gain is not None:
            self.gain_factor = 10 ** (float(song.replaygain_track_gain) / DECIBELS_PER_DECADE)

        file_service = get_file_service()
        name, key = file_service.split_ref(song.file)
        local = await self.exit_stack.enter_async_context(file_service.backend(name).open_local(key))
        self.container = await asyncio.to_thread(av.open, str(local))
        self.exit_stack.push_async_callback(self.close_container)
        await asyncio.to_thread(self.start_reading, start_frame)

    async def close_container(self) -> None:
        await asyncio.to_thread(self.container.close)

    def start_reading(self, start_frame: int) -> None:
        self.start_frame = start_frame
        self.resampler = av.AudioResampler(format="s16", layout="stereo", rate=SAMPLE_RATE)
        self.is_position_known = True
        stream = self.container.streams.audio[0]
        seek_seconds = start_frame / SAMPLE_RATE - SEEK_BACK_SECONDS
        if seek_seconds > 0:
            # The first frame of the file is where the song starts, whatever the container says its start time is
            for frame in self.container.decode(stream):
                self.first_pts = frame.pts
                break
            self.container.seek(round(seek_seconds * av.time_base))
            self.is_position_known = False
        self.frame_iterator = self.container.decode(stream)

    # endregion

    # region Read

    async def read_block(self) -> bytes:
        # An empty block is the end of the song. A cancel waits for the thread, so the file is never closed under it
        reading = asyncio.ensure_future(asyncio.to_thread(self.read_block_sync))
        try:
            return await asyncio.shield(reading)
        except asyncio.CancelledError:
            await asyncio.wait([reading])
            raise

    def read_block_sync(self) -> bytes:
        remaining_frames = self.total_frames - self.start_frame - self.given_frames
        if remaining_frames <= 0:
            return b""
        block_frames = min(BLOCK_FRAMES, remaining_frames)
        self.fill_pending(block_frames)
        block = self.take_pending(block_frames)
        self.given_frames += block_frames
        return self.apply_gain(block)

    def fill_pending(self, block_frames: int) -> None:
        stream = self.container.streams.audio[0]
        while self.pending_frames < block_frames and not self.is_file_ended:
            for frame in self.frame_iterator:
                self.add_decoded_frame(frame, stream)
                if self.pending_frames >= block_frames:
                    break
            else:
                self.flush_resampler()
                self.is_file_ended = True

    def add_decoded_frame(self, frame: av.AudioFrame, stream: av.audio.stream.AudioStream) -> None:
        if not self.is_position_known:
            # The first frame after a seek says where in the song the reading is
            if frame.pts is None or self.first_pts is None:
                raise ValueError(f"The file of the song {self.song_id} has no times to seek by")
            seconds = (frame.pts - self.first_pts) * stream.time_base
            self.next_frame_index = round(float(seconds) * SAMPLE_RATE)
            self.is_position_known = True
        for resampled in self.resampler.resample(frame):
            self.add_resampled_frame(resampled)

    def flush_resampler(self) -> None:
        for resampled in self.resampler.resample(None):
            self.add_resampled_frame(resampled)

    def add_resampled_frame(self, frame: av.AudioFrame) -> None:
        # The frames before the start of the reading are dropped
        samples = frame.to_ndarray().reshape(-1, CHANNELS)
        skipped_frames = max(0, self.start_frame - self.next_frame_index)
        self.next_frame_index += samples.shape[0]
        if skipped_frames >= samples.shape[0]:
            return
        kept = samples[skipped_frames:]
        self.pending_arrays.append(kept)
        self.pending_frames += kept.shape[0]

    def take_pending(self, block_frames: int) -> numpy.ndarray:
        # What the file did not give is silence
        joined = numpy.zeros((0, CHANNELS), dtype=numpy.int16)
        if self.pending_arrays:
            joined = numpy.concatenate(self.pending_arrays)
        if joined.shape[0] < block_frames:
            silence = numpy.zeros((block_frames - joined.shape[0], CHANNELS), dtype=numpy.int16)
            joined = numpy.concatenate([joined, silence])
        rest = joined[block_frames:]
        self.pending_arrays = []
        self.pending_frames = rest.shape[0]
        if rest.shape[0] > 0:
            self.pending_arrays.append(rest)
        return joined[:block_frames]

    def apply_gain(self, block: numpy.ndarray) -> bytes:
        if self.gain_factor == 1.0:
            return block.astype("<i2").tobytes()
        scaled = block.astype(numpy.float32) * self.gain_factor
        limited = numpy.clip(scaled, -32768, 32767)
        return limited.astype("<i2").tobytes()

    # endregion
