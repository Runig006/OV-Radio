import tempfile
import unittest
from pathlib import Path

from ov_radio.services.files.converters.ogg_converter import OggConverter
from ov_radio.testing.audio_samples import (
    FFMPEG,
    NO_FFMPEG_REASON,
    SCRATCH_DIR,
    make_audio,
    make_video_audio,
    make_video_only,
    probe,
)


@unittest.skipIf(FFMPEG is None, NO_FFMPEG_REASON)
class OggConverterCase(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self) -> None:
        SCRATCH_DIR.mkdir(parents=True, exist_ok=True)
        self.temp_dir = tempfile.TemporaryDirectory(dir=SCRATCH_DIR)
        self.addCleanup(self.temp_dir.cleanup)
        self.root = Path(self.temp_dir.name)
        self.converter = OggConverter()

    def list_names(self) -> list[str]:
        names = []
        for child in self.root.iterdir():
            names.append(child.name)
        return sorted(names)

    def codecs(self, path: Path) -> list[str]:
        codecs = []
        for stream in probe(path)["streams"]:
            codecs.append(f"{stream['codec_type']}:{stream['codec_name']}")
        return codecs

    def is_ogg(self, path: Path) -> bool:
        return "ogg" in probe(path)["format"]["format_name"].split(",")


class TestOpusStaysAsItIs(OggConverterCase):
    async def test_ogg_opus_is_returned_unchanged(self) -> None:
        source = make_audio(self.root / "song.opus", ["-c:a", "libopus"])
        before = source.read_bytes()

        result = await self.converter.normalize(source)

        self.assertEqual(result, source)
        self.assertEqual(source.read_bytes(), before)
        self.assertEqual(self.list_names(), ["song.opus"])

    async def test_ogg_opus_with_the_ogg_extension_keeps_its_name(self) -> None:
        source = make_audio(self.root / "song.ogg", ["-c:a", "libopus", "-f", "ogg"])

        result = await self.converter.normalize(source)

        self.assertEqual(result, source)
        self.assertEqual(self.list_names(), ["song.ogg"])


class TestOpusInAnotherContainer(OggConverterCase):
    async def test_webm_opus_is_remuxed(self) -> None:
        source = make_audio(self.root / "song.webm", ["-c:a", "libopus"])

        result = await self.converter.normalize(source)

        self.assertEqual(result, self.root / "song.opus")
        self.assertEqual(self.list_names(), ["song.opus"])
        self.assertEqual(self.codecs(result), ["audio:opus"])
        self.assertTrue(self.is_ogg(result))

    async def test_mkv_with_video_and_opus_keeps_only_the_audio(self) -> None:
        source = make_video_audio(self.root / "clip.mkv", ["-c:a", "libopus"])

        result = await self.converter.normalize(source)

        self.assertEqual(result, self.root / "clip.opus")
        self.assertEqual(self.codecs(result), ["audio:opus"])
        self.assertEqual(self.list_names(), ["clip.opus"])

    async def test_webm_named_opus_is_replaced(self) -> None:
        webm = make_audio(self.root / "song.webm", ["-c:a", "libopus"])
        source = webm.rename(self.root / "song.opus")
        self.assertFalse(self.is_ogg(source))

        result = await self.converter.normalize(source)

        self.assertEqual(result, source)
        self.assertTrue(self.is_ogg(result))
        self.assertEqual(self.list_names(), ["song.opus"])


class TestEverythingElseIsEncoded(OggConverterCase):
    async def test_mp3_becomes_opus(self) -> None:
        source = make_audio(self.root / "song.mp3", ["-c:a", "libmp3lame"], seconds=3)

        result = await self.converter.normalize(source)

        self.assertEqual(result, self.root / "song.opus")
        self.assertEqual(self.list_names(), ["song.opus"])
        self.assertEqual(self.codecs(result), ["audio:opus"])
        self.assertTrue(self.is_ogg(result))
        self.assertAlmostEqual(float(probe(result)["format"]["duration"]), 3.0, delta=0.1)

    async def test_flac_m4a_and_vorbis_become_opus(self) -> None:
        sources = [
            make_audio(self.root / "a.flac", ["-c:a", "flac"]),
            make_audio(self.root / "b.m4a", ["-c:a", "aac"]),
            make_audio(self.root / "c.ogg", ["-c:a", "libvorbis"]),
        ]

        results = []
        for source in sources:
            results.append(await self.converter.normalize(source))

        self.assertEqual(self.list_names(), ["a.opus", "b.opus", "c.opus"])
        for result in results:
            self.assertEqual(self.codecs(result), ["audio:opus"])

    async def test_a_cover_stream_is_dropped(self) -> None:
        source = make_video_audio(self.root / "cover.mp4", ["-c:a", "aac"])

        result = await self.converter.normalize(source)

        self.assertEqual(self.codecs(result), ["audio:opus"])

    async def test_tags_of_the_source_are_not_kept(self) -> None:
        source = make_audio(self.root / "song.mp3", ["-c:a", "libmp3lame", "-metadata", "title=Old title"])

        result = await self.converter.normalize(source)

        tags = probe(result)["streams"][0].get("tags", {})
        tags.update(probe(result)["format"].get("tags", {}))
        self.assertNotIn("title", tags)
        self.assertNotIn("TITLE", tags)


class TestFailures(OggConverterCase):
    async def test_a_file_with_no_audio_fails(self) -> None:
        source = make_video_only(self.root / "silent.mkv")

        with self.assertRaises(ValueError) as context:
            await self.converter.normalize(source)

        self.assertIn("no audio stream", str(context.exception))
        self.assertEqual(self.list_names(), ["silent.mkv"])

    async def test_a_file_that_is_not_media_fails(self) -> None:
        source = self.root / "notes.mp3"
        source.write_text("this is not audio", encoding="utf-8")

        with self.assertRaises(Exception):
            await self.converter.normalize(source)

        self.assertEqual(self.list_names(), ["notes.mp3"])

    async def test_a_truncated_file_leaves_no_partial_output(self) -> None:
        good = make_audio(self.root / "good.flac", ["-c:a", "flac"], seconds=3)
        source = self.root / "cut.flac"
        source.write_bytes(good.read_bytes()[:40])
        good.unlink()

        try:
            await self.converter.normalize(source)
        except Exception:
            pass

        self.assertNotIn("cut.converting.opus", self.list_names())


if __name__ == "__main__":
    unittest.main()
