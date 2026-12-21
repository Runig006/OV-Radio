import asyncio
import os
from pathlib import Path

import av
from av.audio.stream import AudioStream
from av.container import InputContainer, OutputContainer

from ov_radio.errors.invalid_input_error import InvalidInputError

# Encoding, bits per second and the only rate Opus works at
OPUS_BITRATE = 128_000
OPUS_RATE = 48_000

OPUS_SUFFIX = ".opus"


class OggConverter:
    # Everything the catalog keeps is Ogg Opus; works on local files of the staging/work folders

    async def normalize(self, path: Path) -> Path:
        # Blocking work of FFmpeg, off the event loop
        return await asyncio.to_thread(self.normalize_sync, path)

    def normalize_sync(self, path: Path) -> Path:
        # Result beside the input under a temporary name, the input is replaced once it is complete
        final = path.with_suffix(OPUS_SUFFIX)
        converting = path.with_name(f"{path.stem}.converting{OPUS_SUFFIX}")

        with av.open(str(path)) as source:
            stream = self.find_audio_stream(source, path)
            if stream.codec_context.name == "opus" and self.is_ogg(source):
                return path

            try:
                with av.open(str(converting), mode="w", format="ogg") as target:
                    if stream.codec_context.name == "opus":
                        self.remux(source, stream, target)
                    else:
                        self.encode(source, stream, target)
            except BaseException:
                converting.unlink(missing_ok=True)
                raise

        # Swap, the original goes away unless the result took its name
        if final != path:
            path.unlink(missing_ok=True)
        os.replace(converting, final)
        return final

    def find_audio_stream(self, source: InputContainer, path: Path) -> AudioStream:
        # First audio stream, the one that is kept
        for stream in source.streams.audio:
            return stream
        raise InvalidInputError(f"{path.name} has no audio stream")

    def is_ogg(self, source: InputContainer) -> bool:
        # format name lists the names of the container, e.g. "matroska,webm" or "ogg"
        return "ogg" in source.format.name.split(",")

    def remux(self, source: InputContainer, stream: AudioStream, target: OutputContainer) -> None:
        # Opus in another container, packets copied without encoding
        output = target.add_stream_from_template(stream)
        for packet in source.demux(stream):
            if packet.dts is None:
                continue
            packet.stream = output
            target.mux(packet)

    def encode(self, source: InputContainer, stream: AudioStream, target: OutputContainer) -> None:
        # Anything else decoded and encoded to Opus, mono stays mono
        layout = "stereo"
        if stream.codec_context.channels == 1:
            layout = "mono"
        output = target.add_stream("libopus", rate=OPUS_RATE, layout=layout)
        output.codec_context.bit_rate = OPUS_BITRATE

        for frame in source.decode(stream):
            frame.pts = None
            for packet in output.encode(frame):
                target.mux(packet)

        # Flush the encoder
        for packet in output.encode(None):
            target.mux(packet)
