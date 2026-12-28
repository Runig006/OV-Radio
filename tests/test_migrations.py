from ov_radio.testing.test_environment import TEMP_DIR

import json
import os
import sqlite3
import subprocess
import sys
import unittest
from typing import Any

from ov_radio.services.secret_cipher import get_secret_cipher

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

    def test_the_radios_come_and_the_playlists_lose_their_expiry_and_it_all_goes_back(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0034"])
        self.assertIn("expires_at", self.list_columns("playlists"))
        self.assertEqual(self.list_columns("radios"), [])
        self.assertNotIn("radio_id", self.list_columns("works"))

        self.assert_alembic(["upgrade", "0047"])
        self.assertNotIn("expires_at", self.list_columns("playlists"))
        self.assertEqual(self.list_columns("radios"), ["id", "name", "name_searchable", "created_at", "updated_at", "public",
                                                       "party_token", "auto_discover", "auto_discover_below",
                                                       "auto_discover_count", "auto_discover_user_id", "auto_discover_module"])
        self.assertEqual(self.list_columns("radio_songs"),
                         ["id", "radio_id", "song_id", "sort", "origin", "created_at", "updated_at", "playing"])
        self.assertIn("radio_id", self.list_columns("works"))

        self.assert_alembic(["downgrade", "0034"])
        self.assertIn("expires_at", self.list_columns("playlists"))
        self.assertEqual(self.list_columns("radios"), [])
        self.assertEqual(self.list_columns("radio_songs"), [])
        self.assertNotIn("radio_id", self.list_columns("works"))

    def test_the_owner_of_each_radio_becomes_its_editor_and_comes_back(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0041"])
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            owner = {
                "id": 10,
                "name": "owner",
                "permissions": "[]",
            }
            other = {
                "id": 11,
                "name": "other",
                "permissions": "[]",
            }
            rock = {
                "id": 1,
                "user_id": 11,
                "name": "Rock",
                "name_searchable": "rock",
            }
            pop = {
                "id": 2,
                "user_id": 10,
                "name": "Pop",
                "name_searchable": "pop",
            }
            insert_row(connection, "users", owner)
            insert_row(connection, "users", other)
            insert_row(connection, "radios", rock)
            insert_row(connection, "radios", pop)
            connection.commit()
        finally:
            connection.close()

        self.assert_alembic(["upgrade", "0042"])
        self.assertIn("user_id", self.list_columns("radios"))
        self.assertEqual(self.read_rows("radio_users", "radio_id, user_id, can_edit"), [(1, 11, 1), (2, 10, 1)])

        self.assert_alembic(["upgrade", "0043"])
        self.assertEqual(self.read_rows("radios", "id, public, party_token"), [(1, 0, None), (2, 0, None)])

        self.assert_alembic(["upgrade", "0044"])
        self.assertNotIn("user_id", self.list_columns("radios"))
        self.assertEqual(self.read_rows("radios", "id, name, public, party_token"), [(1, "Rock", 0, None), (2, "Pop", 0, None)])

        # A second editor and a reader come later; going back gives the radio its first editor again
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            reader = {
                "radio_id": 1,
                "user_id": 10,
                "can_edit": 0,
            }
            insert_row(connection, "radio_users", reader)
            connection.execute("UPDATE radios SET public = 1, party_token = 'token' WHERE id = 2")
            connection.commit()
        finally:
            connection.close()
        self.assert_alembic(["downgrade", "0043"])
        self.assertEqual(self.read_rows("radios", "id, user_id"), [(1, 11), (2, 10)])

        self.assert_alembic(["downgrade", "0042"])
        self.assertNotIn("party_token", self.list_columns("radios"))
        self.assertNotIn("public", self.list_columns("radios"))
        self.assertEqual(self.read_rows("radios", "id, user_id"), [(1, 11), (2, 10)])

        self.assert_alembic(["downgrade", "0041"])
        self.assertEqual(self.list_columns("radio_users"), [])
        self.assertEqual(self.read_rows("radios", "id, user_id"), [(1, 11), (2, 10)])

    def test_the_radio_songs_get_their_marker_with_one_per_radio_and_it_goes_back(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0044"])
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            radio = {
                "id": 1,
                "name": "Mix",
                "name_searchable": "mix",
            }
            insert_row(connection, "radios", radio)
            for song_id in (1, 2):
                insert_row(connection, "songs", {"id": song_id})
                entry = {
                    "id": song_id,
                    "radio_id": 1,
                    "song_id": song_id,
                    "sort": song_id,
                    "origin": 1,
                }
                insert_row(connection, "radio_songs", entry)
            connection.commit()
        finally:
            connection.close()

        self.assert_alembic(["upgrade", "0046"])
        self.assertEqual(self.read_rows("radio_songs", "id, radio_id, song_id, playing"), [(1, 1, 1, 0), (2, 1, 2, 0)])

        # A new row has to say it, two markers in a radio are refused, and any number of rows may be unmarked
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            connection.execute("UPDATE radio_songs SET playing = 1 WHERE id = 1")
            connection.commit()
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("UPDATE radio_songs SET playing = 1 WHERE id = 2")
            connection.rollback()
            connection.execute("UPDATE radio_songs SET playing = 0 WHERE id = 1")
            connection.commit()
            columns = connection.execute("PRAGMA table_info(radio_songs)").fetchall()
        finally:
            connection.close()
        playing_column = None
        for column in columns:
            if column[1] == "playing":
                playing_column = column
        self.assertEqual(playing_column[3], 1)
        self.assertIsNone(playing_column[4])

        self.assert_alembic(["downgrade", "0044"])
        self.assertNotIn("playing", self.list_columns("radio_songs"))
        self.assertEqual(self.read_rows("radio_songs", "id, radio_id, song_id"), [(1, 1, 1), (2, 1, 2)])
        self.assert_alembic(["upgrade", "0046"])
        self.assertEqual(self.read_rows("radio_songs", "playing"), [(0,), (0,)])

    def test_the_radios_get_their_automatic_discover_off_with_the_defaults_and_it_goes_back(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0044"])
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            radio = {
                "id": 1,
                "name": "Mix",
                "name_searchable": "mix",
            }
            insert_row(connection, "radios", radio)
            connection.commit()
        finally:
            connection.close()

        self.assert_alembic(["upgrade", "0046"])
        self.assertEqual(self.read_rows("radios", "id, auto_discover, auto_discover_below, auto_discover_count, auto_discover_user_id"),
                         [(1, 0, 3, 5, None)])

        # The defaults only filled the rows: a new row has to say them. The user of the account is kept apart from its row
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            columns = connection.execute("PRAGMA table_info(radios)").fetchall()
            foreign_keys = connection.execute("PRAGMA foreign_key_list(radios)").fetchall()
        finally:
            connection.close()
        for column in columns:
            if column[1] in ("auto_discover", "auto_discover_below", "auto_discover_count"):
                self.assertEqual(column[3], 1)
                self.assertIsNone(column[4])
            if column[1] == "auto_discover_user_id":
                self.assertEqual(column[3], 0)
        self.assertEqual(len(foreign_keys), 1)
        self.assertEqual(foreign_keys[0][2], "users")
        self.assertEqual(foreign_keys[0][3], "auto_discover_user_id")
        self.assertEqual(foreign_keys[0][6], "SET NULL")

        self.assert_alembic(["downgrade", "0044"])
        self.assertNotIn("auto_discover", self.list_columns("radios"))
        self.assertNotIn("auto_discover_user_id", self.list_columns("radios"))
        self.assertEqual(self.read_rows("radios", "id, name"), [(1, "Mix")])

    def test_the_radios_get_their_discover_module_empty_and_it_goes_back(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0046"])
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            radio = {
                "id": 1,
                "name": "Mix",
                "name_searchable": "mix",
                "auto_discover": 1,
                "auto_discover_below": 3,
                "auto_discover_count": 5,
            }
            insert_row(connection, "radios", radio)
            connection.commit()
        finally:
            connection.close()

        self.assert_alembic(["upgrade", "0047"])
        self.assertEqual(self.read_rows("radios", "id, auto_discover, auto_discover_module"), [(1, 1, None)])

        self.assert_alembic(["downgrade", "0046"])
        self.assertNotIn("auto_discover_module", self.list_columns("radios"))
        self.assertEqual(self.read_rows("radios", "id, name, auto_discover"), [(1, "Mix", 1)])

    def read_column_type(self, table: str, column: str) -> str:
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            for row in connection.execute(f"PRAGMA table_info({table})").fetchall():
                if row[1] == column:
                    return row[2].upper()
            raise AssertionError(f"The table {table} has no column {column}")
        finally:
            connection.close()

    def test_the_song_durations_get_milliseconds_and_the_placed_songs_are_altered_and_it_goes_back(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0048"])
        self.assertEqual(self.read_column_type("songs", "duration"), "INTEGER")

        # (id, file, file_status, duration): placed with a file, placed without one, pending, altered, failed, and a placed
        # one that has no duration yet
        songs = [
            (1, "local://a.opus", 3, 185),
            (2, None, 3, 200),
            (3, "local://c.opus", 1, 100),
            (4, "local://d.opus", 4, 90),
            (5, "local://e.opus", 5, 60),
            (6, "local://f.opus", 3, None),
        ]
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            for song_id, file, file_status, duration in songs:
                song = {
                    "id": song_id,
                    "title": f"Song {song_id}",
                    "title_searchable": f"song {song_id}",
                    "file": file,
                    "file_status": file_status,
                    "duration": duration,
                }
                insert_row(connection, "songs", song)
            connection.commit()
        finally:
            connection.close()

        # Only the placed songs with a file are altered, so the placement worker measures them again; the durations stay
        self.assert_alembic(["upgrade", "0049"])
        self.assertEqual(self.read_column_type("songs", "duration"), "DOUBLE")
        self.assertEqual(self.read_rows("songs", "id, file_status, duration"), [
            (1, 4, 185.0),
            (2, 3, 200.0),
            (3, 1, 100.0),
            (4, 4, 90.0),
            (5, 5, 60.0),
            (6, 4, None),
        ])

        # The way back keeps the statuses as they are
        self.assert_alembic(["downgrade", "0048"])
        self.assertEqual(self.read_column_type("songs", "duration"), "INTEGER")
        self.assertEqual(self.read_rows("songs", "id, file_status, duration"), [
            (1, 4, 185),
            (2, 3, 200),
            (3, 1, 100),
            (4, 4, 90),
            (5, 5, 60),
            (6, 4, None),
        ])

    def test_the_external_accounts_come_and_the_works_get_their_user_and_it_all_goes_back(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0038"])
        self.assertEqual(self.list_columns("external_accounts"), [])
        self.assertNotIn("user_id", self.list_columns("works"))

        self.assert_alembic(["upgrade", "0047"])
        self.assertEqual(self.list_columns("external_accounts"),
                         ["id", "user_id", "name", "values_encrypted", "status", "last_error", "renew_at", "created_at",
                          "updated_at"])
        self.assertIn("user_id", self.list_columns("works"))

        self.assert_alembic(["downgrade", "0038"])
        self.assertEqual(self.list_columns("external_accounts"), [])
        self.assertNotIn("user_id", self.list_columns("works"))

    def test_the_youtube_cookies_setting_becomes_the_account_of_the_server_and_goes_back(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0040"])
        cipher = get_secret_cipher()
        cookies = ".youtube.com\tTRUE\t/\tTRUE\t0\tSID\tvalue\n"
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            setting = {
                "id": 1,
                "key": "youtube.cookies",
                "type": "secret",
                "options": json.dumps({"multiline": True}),
                "value": json.dumps(cipher.encrypt(cookies)),
            }
            insert_row(connection, "settings", setting)
            connection.commit()
        finally:
            connection.close()

        self.assert_alembic(["upgrade", "0041"])
        self.assertEqual(self.read_rows("settings", "key"), [])
        rows = self.read_rows("external_accounts", "user_id, name, values_encrypted, status, last_error, renew_at")
        self.assertEqual(len(rows), 1)
        self.assertIsNone(rows[0][0])
        self.assertEqual(rows[0][1], "youtube")
        self.assertEqual(json.loads(cipher.decrypt(rows[0][2])), {"cookies": cookies})
        self.assertEqual(rows[0][3], 1)
        self.assertIsNone(rows[0][4])
        self.assertIsNotNone(rows[0][5])

        self.assert_alembic(["downgrade", "0040"])
        self.assertEqual(self.read_rows("external_accounts", "id"), [])
        rows = self.read_rows("settings", "key, type, options, value")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][0], "youtube.cookies")
        self.assertEqual(rows[0][1], "secret")
        self.assertEqual(json.loads(rows[0][2]), {"multiline": True})
        self.assertEqual(cipher.decrypt(json.loads(rows[0][3])), cookies)

    def test_a_youtube_cookies_setting_without_value_is_dropped_without_an_account(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0040"])
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            setting = {
                "id": 1,
                "key": "youtube.cookies",
                "type": "secret",
                "options": "{}",
                "value": "null",
            }
            insert_row(connection, "settings", setting)
            connection.commit()
        finally:
            connection.close()

        self.assert_alembic(["upgrade", "0041"])

        self.assertEqual(self.read_rows("settings", "key"), [])
        self.assertEqual(self.read_rows("external_accounts", "id"), [])

    def test_the_works_get_their_context_in_the_payload_and_it_goes_back(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0047"])
        source = {
            "type": "youtube.com",
            "ref": {
                "url": "https://youtu.be/x",
            },
        }
        radio_download = {
            **source,
            "radio_id": 1,
        }
        discover_download = {
            **radio_download,
            "target": 5,
        }
        songs = {
            "song_ids": [7, 8],
        }
        meta = {
            "song_ids": [7],
            "modules": [],
        }
        suggest = {
            "radio_id": 1,
            "target": 5,
        }
        # Each old work: id, type, payload, playlist_id, radio_id and user_id
        old_works = [
            (1, 1, {}, 1, None, 1),
            (2, 2, source, None, None, 1),
            (3, 2, radio_download, None, 1, None),
            (4, 2, discover_download, None, 1, None),
            (5, 4, songs, None, None, 1),
            (6, 3, meta, None, None, 1),
            (7, 5, suggest, None, 1, None),
        ]
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            named = {
                "id": 1,
                "name": "Mix",
                "name_searchable": "mix",
            }
            insert_row(connection, "playlists", named)
            insert_row(connection, "radios", named)
            for work_id, work_type, payload, playlist_id, radio_id, user_id in old_works:
                work = {
                    "id": work_id,
                    "type": work_type,
                    "payload": json.dumps(payload),
                    "playlist_id": playlist_id,
                    "radio_id": radio_id,
                    "user_id": user_id,
                    "source_id": "s1",
                }
                insert_row(connection, "works", work)
            connection.commit()
        finally:
            connection.close()

        # The context goes into the payloads, the single downloads and the downloads of songs become imports, the source
        # of the radio its load, and the suggest of a discover and the download it found are dropped
        self.assert_alembic(["upgrade", "0048"])
        self.assertNotIn("playlist_id", self.list_columns("works"))
        self.assertNotIn("radio_id", self.list_columns("works"))
        self.assertNotIn("user_id", self.list_columns("works"))
        self.assertIn("parent_id", self.list_columns("works"))
        self.assertIn("ended_at", self.list_columns("works"))
        self.assertIn("result", self.list_columns("works"))
        imported_source = {
            **source,
            "options": {},
        }
        sync = {
            "playlist_id": 1,
            "account_user_id": 1,
        }
        single_import = {
            "source": imported_source,
            "hint": None,
            "origin": 3,
            "account_user_id": 1,
        }
        radio_source = {
            "radio_id": 1,
            "source": imported_source,
            "account_user_id": None,
        }
        songs_import = {
            **songs,
            "account_user_id": 1,
        }
        expected_works = [
            (1, 1, sync),
            (2, 7, single_import),
            (3, 8, radio_source),
            (5, 7, songs_import),
            (6, 3, meta),
        ]
        self.assertEqual(self.read_works("id, type, payload"), expected_works)

        # A work that ended and the child of a parent have no place in the old works, and go
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            ended = {
                "id": 8,
                "type": 7,
                "payload": json.dumps(songs),
                "ended_at": "2026-12-26 12:00:00",
                "result": json.dumps(songs),
            }
            insert_row(connection, "works", ended)
            child = {
                "id": 9,
                "type": 4,
                "parent_id": 5,
                "payload": json.dumps(songs),
            }
            insert_row(connection, "works", child)
            connection.commit()
        finally:
            connection.close()

        self.assert_alembic(["downgrade", "0047"])
        self.assertNotIn("parent_id", self.list_columns("works"))
        self.assertNotIn("ended_at", self.list_columns("works"))
        self.assertNotIn("result", self.list_columns("works"))
        old_downloads = [
            (1, 1, {}, 1, None, 1),
            (2, 2, source, None, None, 1),
            (3, 2, radio_download, None, 1, None),
            (5, 4, songs, None, None, 1),
            (6, 3, meta, None, None, None),
        ]
        self.assertEqual(self.read_works("id, type, payload, playlist_id, radio_id, user_id"), old_downloads)

    def read_works(self, columns: str) -> list[tuple]:
        # The rows with their payload read
        works = []
        for row in self.read_rows("works", columns):
            values = list(row)
            values[2] = json.loads(values[2])
            works.append(tuple(values))
        return works

    def test_the_devices_table_is_made_and_a_deleted_radio_leaves_its_speakers_in_none(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0049"])
        self.assertEqual(self.list_columns("devices"), [])

        self.assert_alembic(["upgrade", "0050"])
        expected_columns = [
            "id",
            "module",
            "device_key",
            "name",
            "radio_id",
            "volume",
            "output_delay_ms",
            "created_at",
            "updated_at",
        ]
        self.assertEqual(self.list_columns("devices"), expected_columns)
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            connection.execute("PRAGMA foreign_keys=ON")
            insert_row(connection, "radios", {"id": 1})
            device = {
                "id": 1,
                "module": "fake",
                "device_key": "k1",
                "name": "Kitchen",
                "radio_id": 1,
            }
            insert_row(connection, "devices", device)
            twin = dict(device)
            twin["id"] = 2
            with self.assertRaises(sqlite3.IntegrityError):
                insert_row(connection, "devices", twin)
            connection.execute("DELETE FROM radios WHERE id = 1")
            connection.commit()
        finally:
            connection.close()
        self.assertEqual(self.read_rows("devices", "id, radio_id, volume, output_delay_ms"), [(1, None, None, None)])

        self.assert_alembic(["downgrade", "0049"])
        self.assertEqual(self.list_columns("devices"), [])

    def fill_devices(self, delays: list[int | None]) -> None:
        # The speakers of 0050: the id of each is its position, from 1
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            for position, output_delay_ms in enumerate(delays, start=1):
                device = {
                    "id": position,
                    "module": "fake",
                    "device_key": f"k{position}",
                    "name": f"Speaker {position}",
                    "output_delay_ms": output_delay_ms,
                }
                insert_row(connection, "devices", device)
            connection.commit()
        finally:
            connection.close()

    def read_device_options(self) -> list[tuple[int, Any]]:
        # The id and the options of each speaker, with the JSON read
        options = []
        for device_id, text in self.read_rows("devices", "id, options"):
            options.append((device_id, json.loads(text)))
        return options

    def test_the_devices_get_a_label_and_options_and_the_delay_goes_into_the_options_and_back(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0050"])

        # With a delay, without one and with a delay of 0
        self.fill_devices([120, None, 0])
        self.assert_alembic(["upgrade", "0051"])
        columns = self.list_columns("devices")
        self.assertIn("label", columns)
        self.assertIn("options", columns)
        self.assertNotIn("output_delay_ms", columns)
        self.assertEqual(self.read_rows("devices", "id, label"), [(1, None), (2, None), (3, None)])
        self.assertEqual(self.read_device_options(), [
            (1, {"output_delay_ms": 120}),
            (2, {}),
            (3, {"output_delay_ms": 0}),
        ])
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            for column in connection.execute("PRAGMA table_info(devices)").fetchall():
                if column[1] == "options":
                    self.assertEqual(column[3], 1)
                if column[1] == "label":
                    self.assertEqual(column[3], 0)
            connection.execute("UPDATE devices SET label = 'Kitchen', options = '{\"mode\": \"mono\"}' WHERE id = 1")
            connection.execute("UPDATE devices SET options = '{\"output_delay_ms\": 300, \"mode\": \"mono\"}' WHERE id = 2")
            connection.commit()
        finally:
            connection.close()

        # The way back keeps the delay of the ones that have one; the label and the other options are lost
        self.assert_alembic(["downgrade", "0050"])
        columns = self.list_columns("devices")
        self.assertNotIn("label", columns)
        self.assertNotIn("options", columns)
        self.assertEqual(self.read_rows("devices", "id, output_delay_ms"), [(1, None), (2, 300), (3, 0)])

        self.assert_alembic(["upgrade", "0051"])
        self.assertEqual(self.read_device_options(), [
            (1, {}),
            (2, {"output_delay_ms": 300}),
            (3, {"output_delay_ms": 0}),
        ])

    def test_the_devices_move_their_delays_in_batches_whatever_their_number(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0050"])
        delays = []
        for position in range(1, 1202):
            if position % 2 == 0:
                delays.append(position)
            else:
                delays.append(None)
        self.fill_devices(delays)

        self.assert_alembic(["upgrade", "0051"])
        expected_options = []
        for position, output_delay_ms in enumerate(delays, start=1):
            if output_delay_ms is None:
                expected_options.append((position, {}))
            else:
                expected_options.append((position, {"output_delay_ms": output_delay_ms}))
        self.assertEqual(self.read_device_options(), expected_options)

        self.assert_alembic(["downgrade", "0050"])
        expected_delays = []
        for position, output_delay_ms in enumerate(delays, start=1):
            expected_delays.append((position, output_delay_ms))
        self.assertEqual(self.read_rows("devices", "id, output_delay_ms"), expected_delays)

    def read_user_permissions(self) -> list[list[str]]:
        permissions = []
        for row in self.read_rows("users", "permissions"):
            permissions.append(json.loads(row[0]))
        return permissions

    def test_who_manages_the_users_gets_the_settings_permission_and_it_goes_back(self) -> None:
        DATABASE_PATH.unlink(missing_ok=True)
        self.assert_alembic(["upgrade", "0051"])
        # The admin 0004 makes manages the users, and so does the manager; the listener does not
        listener = {
            "id": 10,
            "name": "listener",
            "permissions": '["library.view"]',
        }
        manager = {
            "id": 11,
            "name": "manager",
            "permissions": '["users.manage"]',
        }
        connection = sqlite3.connect(DATABASE_PATH)
        try:
            insert_row(connection, "users", listener)
            insert_row(connection, "users", manager)
            connection.commit()
        finally:
            connection.close()
        old_permissions = self.read_user_permissions()

        self.assert_alembic(["upgrade", "0052"])
        admin_permissions = ["library.view", "library.edit", "library.add", "playlists.create", "users.manage",
                             "settings.manage"]
        new_permissions = [admin_permissions, ["library.view"], ["users.manage", "settings.manage"]]
        self.assertEqual(self.read_user_permissions(), new_permissions)

        self.assert_alembic(["downgrade", "0051"])
        self.assertEqual(self.read_user_permissions(), old_permissions)

    def test_there_is_one_head(self) -> None:
        heads = self.assert_alembic(["heads"]).strip().splitlines()
        self.assertEqual(len(heads), 1, msg=heads)


if __name__ == "__main__":
    unittest.main()
