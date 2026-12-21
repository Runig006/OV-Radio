import asyncio
import os
import uuid
from fractions import Fraction
from pathlib import Path

import av

from ov_radio.errors.invalid_input_error import InvalidInputError
from ov_radio.services.files.opus_tags import WORK_FOLDER, OpusTags


class AudioCutter:
    # The part of an Ogg Opus file between two points stays, the rest goes. The packets are copied as they are, so the
    # audio is not encoded again and the cut falls on the packet edges (20 ms). The comments of the file are kept

    def __init__(self) -> None:
        self.tags = OpusTags()

    async def cut(self, path: Path, start_ms: int, end_ms: int) -> None:
        # Blocking work of FFmpeg, off the event loop
        await asyncio.to_thread(self.cut_sync, path, start_ms, end_ms)

    def cut_sync(self, path: Path, start_ms: int, end_ms: int) -> None:
        # Written in a copy that replaces the file when it is complete: a failure leaves the audio as it was
        if start_ms < 0 or end_ms <= start_ms:
            raise InvalidInputError(f"Invalid cut from {start_ms} ms to {end_ms} ms")
        work_dir = path.parent / WORK_FOLDER
        work_dir.mkdir(exist_ok=True)
        copy = work_dir / f"{uuid.uuid4().hex}{path.suffix}"
        try:
            self.copy_packets(path, copy, start_ms, end_ms)
            self.tags.write_comments(copy, self.tags.read(path))
            os.replace(copy, path)
        except BaseException:
            copy.unlink(missing_ok=True)
            raise

    def copy_packets(self, source_path: Path, target_path: Path, start_ms: int, end_ms: int) -> None:
        # The packets that start inside the cut, moved so the first one starts at 0
        with av.open(str(source_path)) as source, av.open(str(target_path), mode="w", format="ogg") as target:
            stream = source.streams.audio[0]
            output = target.add_stream_from_template(stream)
            start = int(Fraction(start_ms, 1000) / stream.time_base)
            end = int(Fraction(end_ms, 1000) / stream.time_base)
            offset: int | None = None
            for packet in source.demux(stream):
                if packet.pts is None or packet.pts < start or packet.pts >= end:
                    continue
                if offset is None:
                    offset = packet.pts
                packet.pts -= offset
                packet.dts -= offset
                packet.stream = output
                target.mux(packet)
        if offset is None:
            raise InvalidInputError(f"No audio from {start_ms} ms to {end_ms} ms in {source_path.name}")
