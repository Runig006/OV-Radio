from collections.abc import Callable
from typing import Any

from ov_radio.models.album import Album
from ov_radio.models.artist import Artist
from ov_radio.models.song import Song

# What the tools show of each row: enough to find and fix it, nothing of files or workers


def get_song_resource(song: Song) -> dict[str, Any]:
    return {
        "id": song.id,
        "title": song.title,
        "artists": get_song_artists(song),
        "albums": get_song_albums(song),
        "genres": get_song_genres(song),
        "duration": song.duration,
        "variant": song.variant,
        "block_meta": song.block_meta,
    }


def get_song_artists(song: Song) -> list[dict[str, Any]]:
    artists = []
    for artist_song in song.artist_songs:
        entry = {
            "artist_id": artist_song.artist_id,
            "name": artist_song.artist.name,
            "is_primary": artist_song.is_primary,
        }
        artists.append(entry)
    return artists


def get_song_albums(song: Song) -> list[dict[str, Any]]:
    albums = []
    for album_song in song.album_songs:
        entry = {
            "album_id": album_song.album_id,
            "name": album_song.album.name,
            "year": album_song.album.year,
            "disc": album_song.disc,
            "track": album_song.track,
            "is_primary": album_song.is_primary,
        }
        albums.append(entry)
    return albums


def get_song_genres(song: Song) -> list[str]:
    genres = []
    for genre_song in song.genre_songs:
        genres.append(genre_song.genre.name)
    return genres


def get_artist_resource(artist: Artist) -> dict[str, Any]:
    return {
        "id": artist.id,
        "name": artist.name,
    }


def get_album_resource(album: Album) -> dict[str, Any]:
    artists = []
    for album_artist in album.album_artists:
        artists.append(get_artist_resource(album_artist.artist))
    return {
        "id": album.id,
        "name": album.name,
        "year": album.year,
        "artists": artists,
    }


def get_resources(models: list[Any], get_resource: Callable[[Any], dict[str, Any]]) -> list[dict[str, Any]]:
    resources = []
    for model in models:
        resources.append(get_resource(model))
    return resources
