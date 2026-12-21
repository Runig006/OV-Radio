from ov_radio.testing.test_environment import TEMP_DIR

import json
import os
import sqlite3
import subprocess
import sys
import unittest
from typing import Any

# The migrations run as the operator runs them, with alembic, on a database of their own
DATABASE_PATH = TEMP_DIR / "migrations.db"


def run_alembic(arguments: list[str]) -> subprocess.CompletedProcess:
    environment = dict(os.environ)
    environment["OV_RADIO_DATABASE_URL"] = "sqlite+aiosqlite:///" + DATABASE_PATH.as_posix()
    command = [sys.executable, "-m", "alembic"]
    command.extend(arguments)
    return subprocess.run(command, env=environment, capture_output=True, text=True)


# The external ids as they were stored before 0029, by table: (id, provider, external_id)
OLD_EXTERNAL_IDS = {
    "song_external_ids": [
        (1, "musicbrainz.org", "recording:11111111-1111-1111-1111-111111111111"),
        (2, "youtube.com", "dQw4w9WgXcQ"),
        (3, "spotify.com", "track:4uLU6hMCjMI75M1A2tKUQC"),
        (4, "local", "0123456789abcdef0123456789abcdef"),
    ],
    "album_external_ids": [
        (1, "musicbrainz.org", "release-group:22222222-2222-2222-2222-222222222222"),
        (2, "wikidata.org", "Q2"),
    ],
    "artist_external_ids": [
        (1, "musicbrainz.org", "artist:33333333-3333-3333-3333-333333333333"),
        (2, "wikipedia.org", "es:Star_Wars:_Episodio_IV"),
        (3, "official_website", "https://band.example"),
        (4, "spotify.com", "artist:0123456789012345678901"),
    ],
    "genre_external_ids": [
        (1, "musicbrainz.org", "genre:44444444-4444-4444-4444-444444444444"),
    ],
}

# The same rows after 0029: (id, provider, key_type, external_id)
NEW_EXTERNAL_IDS = {
    "song_external_ids": [
        (1, "musicbrainz.org", "recording", "11111111-1111-1111-1111-111111111111"),
        (2, "youtube.com", "id", "dQw4w9WgXcQ"),
        (3, "spotify.com", "track", "4uLU6hMCjMI75M1A2tKUQC"),
        (4, "local", "id", "0123456789abcdef0123456789abcdef"),
    ],
    "album_external_ids": [
        (1, "musicbrainz.org", "release-group", "22222222-2222-2222-2222-222222222222"),
        (2, "wikidata.org", "id", "Q2"),
    ],
    "artist_external_ids": [
        (1, "musicbrainz.org", "artist", "33333333-3333-3333-3333-333333333333"),
        (2, "wikipedia.org", "id", "es:Star_Wars:_Episodio_IV"),
        (3, "official_website", "id", "https://band.example"),
        (4, "spotify.com", "artist", "0123456789012345678901"),
    ],
    "genre_external_ids": [
        (1, "musicbrainz.org", "genre", "44444444-4444-4444-4444-444444444444"),
    ],
}

OWNER_COLUMNS = {
    "song_external_ids": "song_id",
    "album_external_ids": "album_id",
    "artist_external_ids": "artist_id",
    "genre_external_ids": "genre_id",
}

OWNER_TABLES = {
    "song_external_ids": "songs",
    "album_external_ids": "albums",
    "artist_external_ids": "artists",
    "genre_external_ids": "genres",
}


def insert_row(connection: sqlite3.Connection, table: str, values: dict[str, Any]) -> None:
    # The columns the test does not name get a value of their type, so the table accepts the row
    columns = {}
    for column in connection.execute(f"PRAGMA table_info({table})").fetchall():
        name = column[1]
        column_type = column[2].upper()
        is_required = column[3] == 1 and column[4] is None
        if name in values:
            columns[name] = values[name]
        elif is_required and "INT" in column_type:
            columns[name] = 0
        elif is_required and "DATETIME" in column_type:
            columns[name] = "2020-01-01 00:00:00"
        elif is_required and "JSON" in column_type:
            columns[name] = "{}"
        elif is_required:
            columns[name] = ""
    names = ", ".join(columns.keys())
    marks = ", ".join(["?"] * len(columns))
    connection.execute(f"INSERT INTO {table} ({names}) VALUES ({marks})", list(columns.values()))


class TestMigrations(unittest.TestCase):

    def assert_alembic(self, arguments: list[str]) -> str:
        result = run_alembic(arguments)
        self.assertEqual(result.returncode, 0, msg=result.stdout + result.stderr)
        return result.stdout + result.stderr

    def test_every_migration_upgrades_and_downgrades_and_the_models_match(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "head"])
        self.assertIn("No new upgrade operations detected", self.assert_alembic(["check"]))
        self.assert_alembic(["downgrade", "base"])
        self.assert_alembic(["upgrade", "head"])

    def list_columns(self, table: str) -> list[str]:
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            names = []
            for column in connection.execute(f"PRAGMA table_info({table})").fetchall():
                names.append(column[1])
            return names
        finally:
            connection.close()

    def read_rows(self, table: str, columns: str) -> list[tuple]:
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            return connection.execute(f"SELECT {columns} FROM {table} ORDER BY id").fetchall()
        finally:
            connection.close()

    def fill_old_external_ids(self) -> None:
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            for table, rows in OLD_EXTERNAL_IDS.items():
                insert_row(connection, OWNER_TABLES[table], {"id": 1})
                for row_id, provider, external_id in rows:
                    values = {
                        "id": row_id,
                        OWNER_COLUMNS[table]: 1,
                        "provider": provider,
                        "external_id": external_id,
                        "extras": "{}",
                    }
                    insert_row(connection, table, values)
            connection.commit()
        finally:
            connection.close()

    def test_the_external_ids_get_their_key_type_and_go_back_as_they_were(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0028"])
        self.fill_old_external_ids()

        self.assert_alembic(["upgrade", "0029"])
        for table, rows in NEW_EXTERNAL_IDS.items():
            self.assertNotIn("extras", self.list_columns(table))
            self.assertEqual(self.read_rows(table, "id, provider, key_type, external_id"), rows)

        self.assert_alembic(["downgrade", "0028"])
        for table, rows in OLD_EXTERNAL_IDS.items():
            self.assertNotIn("key_type", self.list_columns(table))
            self.assertEqual(self.read_rows(table, "id, provider, external_id"), rows)
            extras = self.read_rows(table, "extras")
            self.assertEqual(extras, [("{}",)] * len(rows))

    def test_the_owner_of_each_playlist_becomes_its_editor_and_comes_back(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0029"])
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            insert_row(connection, "users", {"id": 10, "name": "owner", "permissions": "[]"})
            insert_row(connection, "users", {"id": 11, "name": "other", "permissions": "[]"})
            insert_row(connection, "playlists", {"id": 1, "user_id": 11, "name": "Rock", "name_searchable": "rock",
                                                   "public": 0})
            insert_row(connection, "playlists", {"id": 2, "user_id": 10, "name": "Pop", "name_searchable": "pop",
                                                   "public": 0})
            connection.commit()
        finally:
            connection.close()

        self.assert_alembic(["upgrade", "0030"])
        self.assertNotIn("user_id", self.list_columns("playlists"))
        self.assertEqual(self.read_rows("playlist_users", "playlist_id, user_id, can_edit"), [(1, 11, 1), (2, 10, 1)])

        self.assert_alembic(["downgrade", "0029"])
        self.assertEqual(self.read_rows("playlists", "id, user_id"), [(1, 11), (2, 10)])

    def test_the_permissions_get_their_new_names_and_go_back_as_they_were(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0030"])
        # The admin 0004 makes has every permission of before
        old = ["library.view", "library.manage", "downloads.manage", "playlists.manage", "users.manage"]
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            insert_row(connection, "users", {"id": 10, "name": "listener", "permissions": '["library.view"]'})
            connection.commit()
        finally:
            connection.close()

        self.assert_alembic(["upgrade", "0031"])
        rows = self.read_rows("users", "permissions")
        self.assertEqual(json.loads(rows[0][0]), ["library.view", "library.edit", "library.add", "playlists.create",
                                                   "users.manage"])
        self.assertEqual(json.loads(rows[1][0]), ["library.view"])

        self.assert_alembic(["downgrade", "0030"])
        self.assertEqual(json.loads(self.read_rows("users", "permissions")[0][0]), old)

    def test_there_is_one_head(self) -> None:
        heads = self.assert_alembic(["heads"]).strip().splitlines()
        self.assertEqual(len(heads), 1, msg=heads)


if __name__ == "__main__":
    unittest.main()
