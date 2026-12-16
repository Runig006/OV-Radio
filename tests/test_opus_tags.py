import hashlib
import unittest
from pathlib import Path
from typing import Any

from mutagen import MutagenError
from sqlalchemy import select
from sqlalchemy.orm import selectinload

from ov_radio.models.album import Album
from ov_radio.models.album_song import AlbumSong
from ov_radio.models.artist import Artist
from ov_radio.models.artist_song import ArtistSong
from ov_radio.models.song import FileStatus, InfoStatus, Song, SongOrigin
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.services.files.opus_tags import OpusTags
from ov_radio.workers.system.file_placement_worker import FilePlacementWorker
from tests.audio_samples import FFMPEG, NO_FFMPEG_REASON, make_audio, probe
from tests.sync_support import SyncDatabaseCase


class TagsCase(SyncDatabaseCase):
    # A scratch database to read songs from; the audio files are real only where a test needs them
    async def asyncSetUp(self) -> None:
        await self.open_database()
        self.tags = OpusTags()

    async def make_song(  # type: ignore[override]
        self,
        title: str = "Song title",
        artists: tuple[str, ...] = ("Ada", "Bo"),
        album: tuple[str, int | None, int | None, int | None] | None = ("Album", 2020, 1, 3),
        info_hint: dict[str, Any] | None = None,
        external_ids: tuple[tuple[str, str], ...] = (),
        file: str | None = None,
        file_status: int = FileStatus.PLACED,
    ) -> int:
        # album is (name, year, disc, track); the first artist is the primary one and the artist of the album
        async with self.plain() as session:
            artist_rows = []
            for name in artists:
                artist = Artist(name=name)
                session.add(artist)
                artist_rows.append(artist)
            await session.flush()

            song = Song(
                title=title,
                file=file,
                file_status=file_status,
                info_status=InfoStatus.PENDING,
                origin=SongOrigin.UPLOAD,
                info_hint=info_hint,
            )
            session.add(song)
            await session.flush()
            for index in range(len(artist_rows)):
                session.add(ArtistSong(song_id=song.id, artist_id=artist_rows[index].id, sort=index, is_primary=index == 0))
            if album is not None:
                name, year, disc, track = album
                album_row = Album(name=name, artist_id=artist_rows[0].id, year=year)
                session.add(album_row)
                await session.flush()
                session.add(AlbumSong(song_id=song.id, album_id=album_row.id, disc=disc, track=track, is_primary=True))
            for provider, external_id in external_ids:
                session.add(SongExternalId(song_id=song.id, provider=provider, external_id=external_id, source="test", extras={}))
            await session.commit()
            return song.id

    def names_of(self, comments: list[tuple[str, str]]) -> list[str]:
        names = []
        for name, value in comments:
            names.append(name)
        return names

    async def load_for_tags(self, song_id: int) -> Song:
        # The song with everything build_comments reads, the way the placement worker loads it
        async with self.plain() as session:
            query = (
                select(Song)
                .where(Song.id == song_id)
                .options(
                    selectinload(Song.album_songs).selectinload(AlbumSong.album).selectinload(Album.artist),
                    selectinload(Song.artist_songs).selectinload(ArtistSong.artist),
                    selectinload(Song.external_ids),
                )
            )
            return await session.scalar(query)


class TestBuildComments(TagsCase):
    async def test_every_comment_comes_from_the_database(self) -> None:
        song_id = await self.make_song(
            info_hint={"release_date": "2020-05-17", "isrc": "ES1234567890"},
            external_ids=(("youtube", "abc"), ("musicbrainz", "mbid")),
        )

        comments = self.tags.build_comments(await self.load_for_tags(song_id))

        self.assertEqual(
            comments,
            [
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
            ],
        )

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
        # First placement with the real tags and a real file: staged, tagged, placed
        staged_file = self.make_opus("first.opus", "title=From the source")
        staged_ref = await self.staging.stage(staged_file)
        song_id = await self.make_song(
            info_hint={"release_date": "2020"},
            external_ids=(("youtube", "abc"),),
            file=staged_ref,
            file_status=FileStatus.PENDING,
        )
        worker = FilePlacementWorker(self.plain, self.service, "local", self.change_queue, self.tags)

        await worker.process({("Song", song_id)})

        song = await self.load_for_tags(song_id)
        self.assertEqual(song.file_status, FileStatus.PLACED)
        _, key = self.service.split_ref(song.file)
        placed = self.db_root / "catalog" / key
        self.assertEqual(self.read_pairs(placed), self.tags.build_comments(song))
        self.assertEqual(song.md5, hashlib.md5(placed.read_bytes()).hexdigest())
        self.assertEqual(song.size, placed.stat().st_size)

        # A new title: the file moves to its new key and its comments follow
        async with self.plain() as session:
            row = await session.get(Song, song_id)
            row.title = "Other title"
            await session.commit()
        await worker.process({("Song", song_id)})

        song = await self.load_for_tags(song_id)
        _, key = self.service.split_ref(song.file)
        placed = self.db_root / "catalog" / key
        self.assertIn("Other title", key)
        self.assertEqual(self.read_pairs(placed), self.tags.build_comments(song))
        self.assertIn(("TITLE", "Other title"), self.read_pairs(placed))
        self.assertEqual(song.md5, hashlib.md5(placed.read_bytes()).hexdigest())


if __name__ == "__main__":
    unittest.main()
