import os
import re
import shutil
import uuid
from decimal import Decimal
from pathlib import Path

from mutagen.oggopus import OggOpus

from ov_radio.models.song import Song
from ov_radio.modules.songs.song_hint import SongHint

# What is not a letter, digit or underscore cannot be in the name of a comment made from a provider
INVALID_NAME_CHARS = re.compile(r"[^A-Z0-9_]")

# Folder beside the file where the copy is written; the backends skip it
WORK_FOLDER = ".tmp"

# Album artist of the albums without artists
VARIOUS_ARTISTS = "Various Artists"

# The gain of Opus is against -23 LUFS (EBU R128), the one of ReplayGain 2.0 against -18, and it counts in 1/256 of a dB
R128_FROM_REPLAYGAIN_DB = Decimal(-5)
R128_STEPS_PER_DB = 256


class OpusTags:
    # The Vorbis comments of an Ogg Opus file, written from the database: the file reflects the song, so every comment
    # that is not built here is removed. No cover; the gain goes the way Opus wants it, R128_TRACK_GAIN, never REPLAYGAIN_*

    def add_comment(self, comments: list[tuple[str, str]], name: str, value: object) -> None:
        # What is not known is not written
        if value is None or value == "":
            return
        comments.append((name, str(value)))

    def build_comments(self, song: Song) -> list[tuple[str, str]]:
        # The song needs album_songs (with album and its album_artists, with artist), artist_songs (with artist) and
        # external_ids loaded.
        # info_hint is the JSON of SongHint; it gives what has no column.
        hint = SongHint.from_info_hint(song.info_hint)
        comments: list[tuple[str, str]] = []

        # Title and artists, one comment per credited artist in credit order
        self.add_comment(comments, "TITLE", song.title)
        for artist_song in song.artist_songs:
            self.add_comment(comments, "ARTIST", artist_song.artist.name)

        # Album, from the primary one
        album_song = song.get_primary_album_song()
        year: int | None = None
        if album_song is not None:
            album = album_song.album
            year = album.year
            # One album artist per artist of the album, in order; no artist is various artists
            if len(album.album_artists) == 0:
                self.add_comment(comments, "ALBUMARTIST", VARIOUS_ARTISTS)
            for album_artist in album.album_artists:
                self.add_comment(comments, "ALBUMARTIST", album_artist.artist.name)
            self.add_comment(comments, "ALBUM", album.name)
            self.add_comment(comments, "TRACKNUMBER", album_song.track)
            self.add_comment(comments, "DISCNUMBER", album_song.disc)

        # Date and ISRC, when known
        date = hint.release_date
        if not date:
            date = year
        self.add_comment(comments, "DATE", date)
        self.add_comment(comments, "ISRC", hint.isrc)

        # The gain the players add to the output gain of the header, so the song plays at the same loudness as the rest
        self.add_comment(comments, "R128_TRACK_GAIN", self.build_r128_gain(song.replaygain_track_gain))

        # The ids of the song, ours and the ones of the providers
        self.add_comment(comments, "OV_RADIO_ID", song.id)
        for external_id in song.external_ids:
            provider = INVALID_NAME_CHARS.sub("_", external_id.provider.upper())
            self.add_comment(comments, f"{provider}_ID", external_id.external_id)
        return comments

    def build_r128_gain(self, replaygain: Decimal | None) -> int | None:
        # The ReplayGain of the song (dB against -18 LUFS) as a Q7.8 number of dB against -23 LUFS
        if replaygain is None:
            return None
        return round((replaygain + R128_FROM_REPLAYGAIN_DB) * R128_STEPS_PER_DB)

    def write(self, path: Path, comments: list[tuple[str, str]]) -> None:
        # Written in a copy that replaces the file when it is complete: a failure leaves the audio as it was
        work_dir = path.parent / WORK_FOLDER
        work_dir.mkdir(exist_ok=True)
        copy = work_dir / f"{uuid.uuid4().hex}{path.suffix}"
        try:
            shutil.copy2(path, copy)
            self.write_comments(copy, comments)
            os.replace(copy, path)
        except BaseException:
            copy.unlink(missing_ok=True)
            raise

    def write_comments(self, path: Path, comments: list[tuple[str, str]]) -> None:
        # Straight into the file, for one that is already a work copy
        audio = OggOpus(path)
        audio.tags.clear()
        for name, value in comments:
            audio.tags.append((name, value))
        audio.save()

    def read(self, path: Path) -> list[tuple[str, str]]:
        # The comments of the file as they are stored, in order
        audio = OggOpus(path)
        return list(audio.tags)
