import re

from ov_radio.models.album import Album
from ov_radio.models.artist import Artist
from ov_radio.models.playlist import Playlist
from ov_radio.models.song import Song

# Folder of the songs without primary album or artist; entity folders always end in " (<id>)", so it never collides
UNKNOWN_DIR = "_Unknown"

# Folder of the albums without artists (various artists), in place of the one of the first artist
VARIOUS_DIR = "_Various"

# Folder of the playlists, beside the ones of the artists
PLAYLISTS_DIR = "_Playlists"


class PathBuilder:
    # Pure catalog layout functions - no I/O, no queries

    @staticmethod
    def clean_name(name: str) -> str:
        # Remove forbidden characters and normalize
        result = []
        for char in name:
            if ord(char) < 32:
                # Control character, skip
                continue
            if char in '<>:"/\\|?*':
                # Forbidden character, skip
                continue
            result.append(char)

        # Collapse whitespace to one space
        result_str = "".join(result)
        result_str = re.sub(r"\s+", " ", result_str)

        # Strip leading/trailing whitespace
        result_str = result_str.strip()

        # Strip trailing dots and spaces
        result_str = result_str.rstrip(". ")

        # Cut to 120 chars and strip again
        if len(result_str) > 120:
            result_str = result_str[:120].rstrip(". ")

        # Empty -> "_"
        if not result_str:
            result_str = "_"
        return result_str

    @staticmethod
    def folder_name(name: str, entity_id: int) -> str:
        # Cleaned name, then " (<id>)"
        return f"{PathBuilder.clean_name(name)} ({entity_id})"

    @staticmethod
    def artist_dir(artist: Artist) -> str:
        # Return artist directory name
        return PathBuilder.folder_name(artist.name, artist.id)

    @staticmethod
    def artist_images_dir(artist: Artist) -> str:
        # Return artist images directory
        return f"{PathBuilder.artist_dir(artist)}/images"

    @staticmethod
    def album_dir(album: Album) -> str:
        # Return album directory name, under the folder of its first artist; the album_artists must be loaded
        artist_dir = VARIOUS_DIR
        artist = album.get_first_artist()
        if artist is not None:
            artist_dir = PathBuilder.artist_dir(artist)
        album_folder = PathBuilder.folder_name(album.name, album.id)
        return f"{artist_dir}/{album_folder}"

    @staticmethod
    def album_music_dir(album: Album) -> str:
        # Return album music directory
        return f"{PathBuilder.album_dir(album)}/music"

    @staticmethod
    def album_images_dir(album: Album) -> str:
        # Return album images directory
        return f"{PathBuilder.album_music_dir(album)}/images"

    @staticmethod
    def song_music_dir(song: Song) -> str:
        # Music folder, under the primary album, else the primary artist, else the unknown folder
        album = song.get_primary_album()
        if album is not None:
            return PathBuilder.album_music_dir(album)

        artist = song.get_primary_artist()
        if artist is not None:
            return f"{PathBuilder.artist_dir(artist)}/music"

        return f"{UNKNOWN_DIR}/music"

    @staticmethod
    def song_file(song: Song, extension: str = ".opus") -> str:
        # Return song file path
        music_dir = PathBuilder.song_music_dir(song)
        files_dir = f"{music_dir}/files"

        # Track prefix from the primary album, D-NN when disc > 1
        album_song = song.get_primary_album_song()
        prefix = ""
        if album_song is not None and album_song.track is not None:
            if album_song.disc and album_song.disc > 1:
                prefix = f"{album_song.disc}-{album_song.track:02d} - "
            else:
                prefix = f"{album_song.track:02d} - "

        # Build name
        name = PathBuilder.folder_name(song.title, song.id)
        file_name = f"{prefix}{name}{extension}"

        return f"{files_dir}/{file_name}"

    @staticmethod
    def download_name(song: Song, extension: str) -> str:
        # Name of a song file downloaded by the user, "<primary artist> - <title>", without the ids of the catalog; the
        # artist_songs must be loaded
        name = song.title
        artist = song.get_primary_artist()
        if artist is not None:
            name = f"{artist.name} - {song.title}"
        return f"{PathBuilder.clean_name(name)}{extension}"

    @staticmethod
    def song_images_dir(song: Song) -> str:
        # A folder of its own under the images of the music folder: the cover of the song never shares its key with the
        # one of the album or of another song, so moving one never takes the other
        music_dir = PathBuilder.song_music_dir(song)
        return f"{music_dir}/images/{PathBuilder.folder_name(song.title, song.id)}"

    @staticmethod
    def playlist_images_dir(playlist: Playlist) -> str:
        # Return playlist images directory
        return f"{PLAYLISTS_DIR}/{PathBuilder.folder_name(playlist.name, playlist.id)}/images"

    @staticmethod
    def image_file(images_dir: str, sha1: str, extension: str = ".webp") -> str:
        # Return image file path
        return f"{images_dir}/{sha1}{extension}"
