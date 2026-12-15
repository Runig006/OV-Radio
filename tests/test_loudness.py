import math
import os
import shutil
import tempfile
import unittest
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

# The database and the storage live in a temporary folder. Set before ov_radio reads its settings.
_TEMP = tempfile.TemporaryDirectory()
DATABASE_URL = "sqlite+aiosqlite:///" + _TEMP.name.replace("\\", "/") + "/test.db"
os.environ.setdefault("DATABASE_URL", DATABASE_URL)
os.environ.setdefault("STORAGE_DIR", _TEMP.name)
os.environ.setdefault("SECRET_KEY", "test")

import av  # noqa: E402
import mutagen  # noqa: E402
import numpy  # noqa: E402
from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from mutagen.id3 import ID3, TXXX  # noqa: E402
from sqlmodel import SQLModel  # noqa: E402
from sqlmodel.ext.asyncio.session import AsyncSession  # noqa: E402

from ov_radio.audio.loudness import LoudnessError, parse_rsgain_output, scan_loudness  # noqa: E402
from ov_radio.audio.tags import write_tags  # noqa: E402
from ov_radio.controllers.resources import present_event  # noqa: E402
from ov_radio.controllers.resources.subsonic_resource import SubsonicResource  # noqa: E402
from ov_radio.database import create_database_engine  # noqa: E402
from ov_radio.entities.files import SongTags  # noqa: E402
from ov_radio.entities.inputs import SongInput  # noqa: E402
from ov_radio.entities.results import Loudness  # noqa: E402
from ov_radio.event_hub import EventHub  # noqa: E402
from ov_radio.ingest.loudness_scanner import LoudnessScanner  # noqa: E402
from ov_radio.ingest.song_placer import SongPlacer  # noqa: E402
from ov_radio.models import Album, Artist, Song, SongStatus  # noqa: E402
from ov_radio.repositories import SongRepository  # noqa: E402
from ov_radio.services.song_service import SongService  # noqa: E402
from ov_radio.settings import get_settings  # noqa: E402
from ov_radio.storage import Storage, get_storage  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
# Ten silent MPEG frames of 128 kbps: the audio of the test mp3
MP3_FRAMES = b"\xff\xfb\x90\x00" + bytes(413)
HAS_RSGAIN: bool = shutil.which("rsgain") is not None
# What rsgain prints for three files of an album, as seen on the real catalog
RSGAIN_OUTPUT = (
    "Filename\tLoudness (LUFS)\tGain (dB)\tPeak\t Peak (dB)\tPeak Type\tClipping Adjustment?\n"
    "01 - Gordo.opus\t-9.06\t-8.94\t1.082731\t0.69\tTrue\tN\n"
    "02 - No se vale.opus\t-9.10\t-8.90\t1.033725\t0.29\tTrue\tN\n"
    "03 - PLIS.opus\t-9.27\t-8.73\t1.053584\t0.45\tTrue\tN\n"
    "Album\t-9.14\t-8.86\t1.082731\t0.69\tTrue\tN\n"
)


def make_opus(path: Path, amplitude: float, seconds: float = 3.0) -> None:
    # A real Opus file: a 440 Hz tone at the amplitude given, so two files measure differently
    path.parent.mkdir(parents=True, exist_ok=True)
    rate = 48000
    with av.open(str(path), "w", format="ogg") as container:
        stream = container.add_stream("libopus", rate=rate)
        stream.layout = "stereo"
        samples = int(rate * seconds)
        tone = (numpy.sin(2 * math.pi * 440 * numpy.arange(samples) / rate) * amplitude).astype(numpy.float32)
        planes = numpy.stack([tone, tone])
        frame = av.AudioFrame.from_ndarray(planes, format="fltp", layout="stereo")
        frame.sample_rate = rate
        for packet in stream.encode(frame):
            container.mux(packet)
        for packet in stream.encode(None):
            container.mux(packet)


def tags(**replaygain) -> SongTags:
    return SongTags(
        title="Song", artists=["Artist"], album=None, album_artist=None, year=None, track=None, disc=None,
        genres=[], musicbrainz_recording_id=None, musicbrainz_album_id=None, musicbrainz_artist_ids=[],
        musicbrainz_album_artist_id=None, **replaygain,
    )


GAINS = {
    "replaygain_track_gain": Decimal("-8.94"),
    "replaygain_track_peak": Decimal("1.082731"),
    "replaygain_album_gain": Decimal("-8.86"),
    "replaygain_album_peak": Decimal("1.082731"),
}


class RsgainOutputTest(unittest.TestCase):
    def test_rows_in_order_and_the_album(self) -> None:
        paths = [Path("/x/01 - Gordo.opus"), Path("/x/02 - No se vale.opus"), Path("/x/03 - PLIS.opus")]
        tracks, album = parse_rsgain_output(RSGAIN_OUTPUT, paths)
        self.assertEqual(tracks[0], Loudness(gain=Decimal("-8.94"), peak=Decimal("1.082731")))
        self.assertEqual(tracks[2], Loudness(gain=Decimal("-8.73"), peak=Decimal("1.053584")))
        self.assertEqual(album, Loudness(gain=Decimal("-8.86"), peak=Decimal("1.082731")))

    def test_rows_that_do_not_match_the_files_raise(self) -> None:
        with self.assertRaises(LoudnessError):
            parse_rsgain_output(RSGAIN_OUTPUT, [Path("/x/01 - Gordo.opus")])
        with self.assertRaises(LoudnessError):
            parse_rsgain_output(RSGAIN_OUTPUT, [Path("/x/a.opus"), Path("/x/b.opus"), Path("/x/c.opus")])


class ReplayGainTagsTest(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.folder = Path(self.temp.name)

    def test_opus_gets_vorbis_comments_and_loses_them(self) -> None:
        path = self.folder / "song.opus"
        make_opus(path, 0.5)
        write_tags(path, tags(**GAINS))
        audio = mutagen.File(path)
        self.assertEqual(audio["REPLAYGAIN_TRACK_GAIN"], ["-8.94 dB"])
        self.assertEqual(audio["REPLAYGAIN_TRACK_PEAK"], ["1.082731"])
        self.assertEqual(audio["REPLAYGAIN_ALBUM_GAIN"], ["-8.86 dB"])
        self.assertEqual(audio["REPLAYGAIN_ALBUM_PEAK"], ["1.082731"])
        self.assertEqual(audio["title"], ["Song"])
        write_tags(path, tags())
        audio = mutagen.File(path)
        self.assertNotIn("REPLAYGAIN_TRACK_GAIN", audio)
        self.assertNotIn("REPLAYGAIN_ALBUM_PEAK", audio)

    def test_mp3_gets_txxx_frames_and_old_lower_case_ones_go(self) -> None:
        path = self.folder / "song.mp3"
        path.write_bytes(MP3_FRAMES * 10)
        old = ID3()
        old.add(TXXX(encoding=3, desc="replaygain_track_gain", text=["+1.00 dB"]))
        old.save(str(path))
        write_tags(path, tags(**GAINS))
        id3 = ID3(str(path))
        descriptions = sorted(frame.desc for frame in id3.getall("TXXX"))
        self.assertEqual(descriptions, [
            "REPLAYGAIN_ALBUM_GAIN", "REPLAYGAIN_ALBUM_PEAK", "REPLAYGAIN_TRACK_GAIN", "REPLAYGAIN_TRACK_PEAK",
        ])
        self.assertEqual(id3["TXXX:REPLAYGAIN_TRACK_GAIN"].text, ["-8.94 dB"])


class SubsonicReplayGainTest(unittest.TestCase):
    def test_only_with_both_gains(self) -> None:
        song = Song(title="Song", status=SongStatus.READY, file="music/a/b.opus", **GAINS)
        self.assertEqual(SubsonicResource.song(song)["replayGain"], {
            "trackGain": -8.94, "trackPeak": 1.082731, "albumGain": -8.86, "albumPeak": 1.082731,
        })
        song.forget_loudness()
        self.assertNotIn("replayGain", SubsonicResource.song(song))


def use_test_settings() -> None:
    # The app reads its settings once; the other test modules change these variables too, so this one sets them back
    os.environ["DATABASE_URL"] = DATABASE_URL
    os.environ["STORAGE_DIR"] = _TEMP.name
    get_settings.cache_clear()
    get_storage.cache_clear()


class LoudnessDatabaseTest(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls) -> None:
        use_test_settings()
        config = Config(str(ROOT / "alembic.ini"))
        config.set_main_option("script_location", str(ROOT / "migrations"))
        command.upgrade(config, "head")

    async def asyncSetUp(self) -> None:
        use_test_settings()
        self.engine = create_database_engine(DATABASE_URL)
        self.addAsyncCleanup(self.engine.dispose)
        async with self.engine.begin() as connection:
            for table in reversed(SQLModel.metadata.sorted_tables):
                await connection.execute(table.delete())
        self.storage: Storage = get_storage()
        self.pushed: list[int] = []
        self.place_worker = SimpleNamespace(push=self.pushed.append)

    def session(self) -> AsyncSession:
        return AsyncSession(self.engine, expire_on_commit=False)

    async def album(self, name: str) -> int:
        async with self.session() as session:
            artist = Artist(name=name + " band")
            session.add(artist)
            await session.flush()
            album = Album(name=name, artist_id=artist.id)
            session.add(album)
            await session.commit()
            return album.id

    async def ready_song(self, title: str, album_id: int | None, amplitude: float, track: int | None = None) -> int:
        # READY in the catalog with a real Opus file, never scanned
        file = "music/{}/{}.opus".format(album_id or "singles", title)
        make_opus(self.storage.path(file), amplitude)
        async with self.session() as session:
            song = Song(title=title, status=SongStatus.READY, album_id=album_id, file=file, track=track)
            session.add(song)
            await session.commit()
            return song.id

    async def song(self, song_id: int) -> Song:
        async with self.session() as session:
            return await SongRepository(session).find_with_relations(song_id)

    async def scan(self, song_ids: list[int]) -> list[int]:
        async with self.session() as session:
            return await LoudnessScanner(session, EventHub(present_event), self.place_worker).scan(song_ids)

    async def test_pending_are_ready_songs_without_both_gains(self) -> None:
        album_id: int = await self.album("Pending")
        first: int = await self.ready_song("One", album_id, 0.5)
        async with self.session() as session:
            session.add(Song(title="Downloading", status=SongStatus.DOWNLOADING))
            await session.commit()
            self.assertEqual(await SongRepository(session).ids_without_loudness(), [first])

    @unittest.skipUnless(HAS_RSGAIN, "rsgain is not installed")
    async def test_rsgain_scans_files_as_an_album(self) -> None:
        loud: Path = Path(_TEMP.name) / "scan" / "loud.opus"
        quiet: Path = Path(_TEMP.name) / "scan" / "quiet.opus"
        make_opus(loud, 0.8)
        make_opus(quiet, 0.1)
        tracks, album = await scan_loudness([loud, quiet])
        # Louder needs less gain; the album sits between both
        self.assertLess(tracks[0].gain, tracks[1].gain)
        self.assertTrue(tracks[0].gain <= album.gain <= tracks[1].gain)
        self.assertGreater(tracks[0].peak, tracks[1].peak)

    @unittest.skipUnless(HAS_RSGAIN, "rsgain is not installed")
    async def test_one_song_scans_its_whole_album_and_the_placer_writes_it(self) -> None:
        album_id: int = await self.album("Whole")
        first: int = await self.ready_song("One", album_id, 0.8, 1)
        second: int = await self.ready_song("Two", album_id, 0.2, 2)
        single: int = await self.ready_song("Single", None, 0.5)
        changed: list[int] = await self.scan([first, single])
        self.assertEqual(sorted(changed), sorted([first, second, single]))
        self.assertEqual(sorted(self.pushed), sorted([first, second, single]))
        one, two, alone = await self.song(first), await self.song(second), await self.song(single)
        self.assertEqual(one.status, SongStatus.PLACE_PENDING)
        self.assertLess(one.replaygain_track_gain, two.replaygain_track_gain)
        self.assertEqual(one.replaygain_album_gain, two.replaygain_album_gain)
        self.assertEqual(alone.replaygain_album_gain, alone.replaygain_track_gain)
        async with self.session() as session:
            await SongPlacer(session, EventHub(present_event), self.place_worker).place([first, second, single])
        placed: Song = await self.song(first)
        self.assertEqual(placed.status, SongStatus.READY)
        audio = mutagen.File(self.storage.path(placed.file))
        self.assertEqual(audio["REPLAYGAIN_TRACK_GAIN"], ["{:.2f} dB".format(one.replaygain_track_gain)])
        self.assertEqual(audio["REPLAYGAIN_ALBUM_GAIN"], ["{:.2f} dB".format(one.replaygain_album_gain)])
        # Tags do not change the audio: scanned again, nothing changes and nothing is placed
        self.pushed.clear()
        self.assertEqual(await self.scan([first]), [])
        self.assertEqual(self.pushed, [])

    async def test_a_song_leaving_an_album_takes_the_album_gain_of_the_rest(self) -> None:
        album_id: int = await self.album("Left")
        leaving: int = await self.ready_song("Leaving", album_id, 0.5, 1)
        staying: int = await self.ready_song("Staying", album_id, 0.5, 2)
        async with self.session() as session:
            for song in await SongRepository(session).with_relations([leaving, staying]):
                song.set_loudness(Loudness(Decimal("-5.00"), Decimal("0.9")), Loudness(Decimal("-6.00"), Decimal("1")))
            await session.commit()
        async with self.session() as session:
            service = SongService(session, EventHub(present_event), self.place_worker)
            await service.save([SongInput.model_validate({"id": leaving, "album": None})])
        left, stayed = await self.song(leaving), await self.song(staying)
        self.assertIsNone(left.replaygain_track_gain)
        self.assertIsNone(left.replaygain_album_gain)
        self.assertEqual(stayed.replaygain_track_gain, Decimal("-5.00"))
        self.assertIsNone(stayed.replaygain_album_gain)
        # Both placed again: the files lose what the database no longer says
        self.assertEqual(sorted(self.pushed), sorted([leaving, staying]))
        self.assertEqual(stayed.status, SongStatus.PLACE_PENDING)
        async with self.session() as session:
            self.assertEqual(await SongRepository(session).ids_without_loudness(), [])


if __name__ == "__main__":
    unittest.main()
