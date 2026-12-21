import asyncio
import os
from pathlib import Path

import av

from ov_radio.errors.invalid_input_error import InvalidInputError

# Pixel format given to libwebp, keeps the alpha of the images that have it
WEBP_PIXEL_FORMAT = "bgra"

WEBP_SUFFIX = ".webp"


class WebpConverter:
    # Every image the catalog keeps is WebP; works on local files of the staging/work folders

    async def normalize(self, path: Path) -> Path:
        # Blocking work of FFmpeg, off the event loop
        return await asyncio.to_thread(self.normalize_sync, path)

    def normalize_sync(self, path: Path) -> Path:
        # Result beside the input under a temporary name, the input is replaced once it is complete
        final = path.with_suffix(WEBP_SUFFIX)
        converting = path.with_name(f"{path.stem}.converting{WEBP_SUFFIX}")

        with av.open(str(path)) as source:
            if not source.streams.video:
                raise InvalidInputError(f"{path.name} has no image")
            stream = source.streams.video[0]
            if stream.codec_context.name == "webp":
                return path

            # First frame only, an animation keeps its first picture
            frame = None
            for decoded in source.decode(stream):
                frame = decoded
                break
            if frame is None:
                raise InvalidInputError(f"{path.name} has no image")

            try:
                with av.open(str(converting), mode="w", format="webp") as target:
                    output = target.add_stream("libwebp")
                    output.codec_context.width = frame.width
                    output.codec_context.height = frame.height
                    output.codec_context.pix_fmt = WEBP_PIXEL_FORMAT

                    picture = frame.reformat(format=WEBP_PIXEL_FORMAT)
                    picture.pts = None
                    for packet in output.encode(picture):
                        target.mux(packet)
                    for packet in output.encode(None):
                        target.mux(packet)
            except BaseException:
                converting.unlink(missing_ok=True)
                raise

        # Swap, the original goes away unless the result took its name
        if final != path:
            path.unlink(missing_ok=True)
        os.replace(converting, final)
        return final
