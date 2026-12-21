from ov_radio.testing.test_environment import TEMP_DIR

import hashlib
import shutil
import unittest
from decimal import Decimal
from pathlib import Path
from typing import Any

from mutagen import MutagenError

from ov_radio.database import session_factory, worker_session_factory
from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.services.crud.album_service import AlbumService
from ov_radio.services.crud.artist_service import ArtistService
from ov_radio.services.crud.song_service import SongService
from ov_radio.services.files.backends.local_backend import LocalBackend
from ov_radio.services.files.backends.staging_files_backend import StagingFilesBackend
from ov_radio.services.files.file_service import FileService
from ov_radio.services.files.opus_tags import OpusTags
from ov_radio.testing.audio_samples import FFMPEG, NO_FFMPEG_REASON, make_audio, probe
from ov_radio.testing.catalog_samples import make_external_id, save_song_values
from ov_radio.testing.database_test_case import DatabaseTestCase
from ov_radio.workers.system.change_queue import ChangeQueue
from ov_radio.workers.system.file_placement_worker import FilePlacementWorker

# Folders of the files of these tests
ROOT_DIR = TEMP_DIR / "opus-tags"
STAGING_MAX_BYTES = 1024 * 1024 * 1024


class TagsCase(DatabaseTestCase):
    # Songs read the way the placement worker reads them; the audio files are real only where a test needs them

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        shutil.rmtree(ROOT_DIR, ignore_errors=True)
        self.work_dir = ROOT_DIR / "work"
        self.work_dir.mkdir(parents=True)
        self.tags = OpusTags()

    async def make_song(self, title: str = "Song title", artists: tuple[str, ...] = ("Ada", "Bo"),
                        album: tuple[str, int | None, int | None, int | None] | None = ("Album", 2020, 1, 3),
                        info_hint: dict[str, Any] | None = None, external_ids: tuple[tuple[str, str], ...] = (),
                        file: str | None = None, file_status: int = FileStatus.PLACED) -> int:
        # album is (name, year, disc, track); the first artist is the primary one and the artist of the album
        async with session_factory() as session:
            artist_items = []
            for name in artists:
                artist_items.append({"name": name})
            artist_rows = await ArtistService(session).save(artist_items)
        artist_entries = []
        for position, artist in enumerate(artist_rows):
            artist_entry = {
                "artist_id": artist.id,
                "is_primary": position == 0,
            }
            artist_entries.append(artist_entry)
        id_entries = []
        for provider, external_id in external_ids:
            id_entries.append(make_external_id(provider, external_id))
        item = {
            "title": title,
            "file": file,
            "file_status": file_status,
            "info_status": InfoStatus.PENDING,
            "origin": SongOrigin.UPLOAD,
            "info_hint": info_hint,
            "artists": artist_entries,
            "external_ids": id_entries,
        }
        if album is not None:
            name, year, disc, track = album
            album_item = {
                "name": name,
                "year": year,
                "artist_ids": [artist_rows[0].id],
            }
            async with session_factory() as session:
                albums = await AlbumService(session).save([album_item])
            album_entry = {
                "album_id": albums[0].id,
                "disc": disc,
                "track": track,
                "is_primary": True,
            }
            item["albums"] = [album_entry]
        async with session_factory() as session:
            songs = await SongService(session).save([item])
        return songs[0].id

    async def load_for_tags(self, song_id: int) -> Song:
        async with session_factory() as session:
            songs = await SongService(session).find_by_ids([song_id])
        return songs[0]

    def names_of(self, comments: list[tuple[str, str]]) -> list[str]:
        names = []
        for name, value in comments:
            names.append(name)
        return names


class TestBuildComments(TagsCase):

    async def test_every_comment_comes_from_the_database(self) -> None:
        song_id = await self.make_song(
            info_hint={"release_date": "2020-05-17", "isrc": "ES1234567890"},
            external_ids=(("youtube", "abc"), ("musicbrainz", "mbid")),
        )

        comments = self.tags.build_comments(await self.load_for_tags(song_id))

        self.assertEqual(comments, [
            ("TITLE", "Song title"),
            ("ARTIST", "Ada"),
            ("ARTIST", "Bo"),
            ("ALBUMARTIST", "Ada"),
            ("ALBUM", "Album"),
            ("TRACKNUMBER", "3"),
            ("DISCNUMBER", "1"),
            ("DATE", "2020-05-17"),
            ("ISRC", "ES1234567890"),
            ("OV_RADIO_ID", str(song_id)),
            ("YOUTUBE_ID", "abc"),
            ("MUSICBRAINZ_ID", "mbid"),
        ])

    async def test_the_date_falls_back_to_the_year_of_the_album(self) -> None:
        song_id = await self.make_song(info_hint={"title": "Song title"})

        comments = self.tags.build_comments(await self.load_for_tags(song_id))

        self.assertIn(("DATE", "2020"), comments)
        self.assertNotIn("ISRC", self.names_of(comments))

    async def test_what_is_not_known_is_not_written(self) -> None:
        song_id = await self.make_song(artists=("Ada",), album=None)

        comments = self.tags.build_comments(await self.load_for_tags(song_id))

        self.assertEqual(comments, [("TITLE", "Song title"), ("ARTIST", "Ada"), ("OV_RADIO_ID", str(song_id))])

    async def test_an_album_without_disc_or_track_writes_neither(self) -> None:
        song_id = await self.make_song(album=("Album", None, None, None))

        names = self.names_of(self.tags.build_comments(await self.load_for_tags(song_id)))

        self.assertIn("ALBUM", names)
        self.assertNotIn("TRACKNUMBER", names)
        self.assertNotIn("DISCNUMBER", names)
        self.assertNotIn("DATE", names)

    async def test_the_replaygain_goes_as_the_r128_gain_of_opus(self) -> None:
        # -3.45 dB against -18 LUFS is -8.45 against -23, in 1/256 of a dB
        song_id = await self.make_song(artists=("Ada",), album=None)
        await save_song_values(song_id, {"replaygain_track_gain": Decimal("-3.45")})

        comments = self.tags.build_comments(await self.load_for_tags(song_id))

        self.assertEqual(comments, [
            ("TITLE", "Song title"),
            ("ARTIST", "Ada"),
            ("R128_TRACK_GAIN", "-2163"),
            ("OV_RADIO_ID", str(song_id)),
        ])

    async def test_the_name_of_a_provider_is_made_a_valid_comment_name(self) -> None:
        song_id = await self.make_song(external_ids=(("last.fm", "x"),))

        comments = self.tags.build_comments(await self.load_for_tags(song_id))

        self.assertIn(("LAST_FM_ID", "x"), comments)


@unittest.skipIf(FFMPEG is None, NO_FFMPEG_REASON)
class TestWriteIntoRealOpus(TagsCase):

    def make_opus(self, name: str, *metadata: str) -> Path:
        args = ["-c:a", "libopus"]
        for item in metadata:
            args += ["-metadata", item]
        return make_audio(self.work_dir / name, args, seconds=2)

    def read_pairs(self, path: Path) -> list[tuple[str, str]]:
        pairs = []
        for name, value in self.tags.read(path):
            pairs.append((name.upper(), value))
        return pairs

    async def test_the_comments_replace_everything_the_file_had(self) -> None:
        path = self.make_opus("a.opus", "title=Old title", "comment=Old comment", "genre=Old genre")
        before = probe(path)
        comments = [("TITLE", "New title"), ("ARTIST", "Ada"), ("ARTIST", "Bo"), ("OV_RADIO_ID", "7")]

        self.tags.write(path, comments)

        self.assertEqual(self.read_pairs(path), comments)
        after = probe(path)
        self.assertEqual(after["streams"][0]["codec_name"], "opus")
        self.assertAlmostEqual(float(after["format"]["duration"]), float(before["format"]["duration"]), places=1)

    async def test_no_copy_is_left_behind(self) -> None:
        path = self.make_opus("a.opus")

        self.tags.write(path, [("TITLE", "x")])

        self.assertEqual(list((self.work_dir / ".tmp").iterdir()), [])
        names = []
        for child in self.work_dir.iterdir():
            names.append(child.name)
        self.assertEqual(sorted(names), [".tmp", "a.opus"])

    async def test_a_file_that_is_not_opus_fails_and_stays_as_it_was(self) -> None:
        path = self.work_dir / "notes.opus"
        path.write_bytes(b"this is not an ogg file at all")

        with self.assertRaises(MutagenError):
            self.tags.write(path, [("TITLE", "x")])

        self.assertEqual(path.read_bytes(), b"this is not an ogg file at all")
        self.assertEqual(list((self.work_dir / ".tmp").iterdir()), [])

    async def test_the_placement_worker_tags_the_file_from_the_database(self) -> None:
        catalog = LocalBackend(ROOT_DIR / "catalog", self.work_dir)
        staging = StagingFilesBackend(LocalBackend(ROOT_DIR / "temp", self.work_dir), "temp", STAGING_MAX_BYTES,
                                      frozenset({".opus"}))
        service = FileService({"local": catalog, "temp": staging}, self.work_dir)
        worker = FilePlacementWorker(worker_session_factory, service, "local", ChangeQueue())

        # First placement with the real tags and a real file: staged, tagged, placed
        staged_ref = await staging.stage(self.make_opus("first.opus", "title=From the source"))
        song_id = await self.make_song(info_hint={"release_date": "2020"}, external_ids=(("youtube", "abc"),),
                                       file=staged_ref, file_status=FileStatus.PENDING)

        await worker.process({("Song", song_id)})

        song = await self.load_for_tags(song_id)
        self.assertEqual(song.file_status, FileStatus.PLACED)
        _, key = service.split_ref(song.file)
        placed = ROOT_DIR / "catalog" / key
        self.assertEqual(self.read_pairs(placed), self.tags.build_comments(song))
        self.assertEqual(song.md5, hashlib.md5(placed.read_bytes()).hexdigest())
        self.assertEqual(song.size, placed.stat().st_size)

        # A new title: the file moves to its new key and its comments follow
        async with session_factory() as session:
            await SongService(session).save([{"id": song_id, "title": "Other title"}])
        await worker.process({("Song", song_id)})

        song = await self.load_for_tags(song_id)
        _, key = service.split_ref(song.file)
        placed = ROOT_DIR / "catalog" / key
        self.assertIn("Other title", key)
        self.assertEqual(self.read_pairs(placed), self.tags.build_comments(song))
        self.assertIn(("TITLE", "Other title"), self.read_pairs(placed))
        self.assertEqual(song.md5, hashlib.md5(placed.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
