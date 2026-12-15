import asyncio
import json
import unittest
from decimal import Decimal
from unittest import mock

from ov_radio.repositories.playlist_song import PlaylistSongRepository
from ov_radio.repositories.song import SongRepository


class FakeResult:
    def __init__(self, rows: list) -> None:
        self.rows = rows

    def all(self) -> list:
        return self.rows


def session_returning(rows: list) -> mock.MagicMock:
    # MariaDB answers SUM() with a DECIMAL; sqlite with an int, so only a fake shows it
    session = mock.MagicMock()
    session.exec = mock.AsyncMock(return_value=FakeResult(rows))
    return session


class DecimalSumsTest(unittest.TestCase):
    def test_playlist_stats_are_ints(self) -> None:
        repository = PlaylistSongRepository(session_returning([(1, 3, Decimal("613"))]))
        stats = asyncio.run(repository.stats([1], [3]))
        self.assertEqual(stats, {1: (3, 613)})
        self.assertIs(type(stats[1][1]), int)
        json.dumps(stats[1])

    def test_album_stats_are_ints(self) -> None:
        repository = SongRepository(session_returning([(7, 2, Decimal("401"))]))
        stats = asyncio.run(repository.album_stats([7], [3]))
        self.assertEqual(stats, {7: (2, 401)})
        self.assertIs(type(stats[7][1]), int)
        json.dumps(stats[7])
