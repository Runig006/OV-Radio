from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import shutil
import sys
import unittest
from unittest.mock import patch

from ov_radio.errors.not_found_error import NotFoundError
from ov_radio.models.song_external_id import SongExternalId
from ov_radio.models.user import Permission
from ov_radio.modules.access.external_key import ExternalKey
from ov_radio.modules.module import Module
from ov_radio.modules.module_registry import DEFAULT_PRIORITY, PARENT_PACKAGE, ModuleRegistry, get_module_registry
from ov_radio.testing.http_test_case import HttpTestCase

# Fake modules written as folders, loaded by a registry of their own
MODULES_DIR = TEMP_DIR / "external-key-modules"

YOUTUBE_DEFINITION = {
    "key_types": {
        "id": {
            "entities": ["songs"],
            "fields": ["id"],
            "url": "https://www.youtube.com/watch?v={id}",
        },
    },
    "icon": "fa-brands fa-youtube",
}

WIKIPEDIA_DEFINITION = {
    "key_types": {
        "id": {
            "entities": ["artists", "albums"],
            "fields": ["language", "title"],
            "url": "https://{language}.wikipedia.org/wiki/{title}",
        },
    },
    "icon": "fa-brands fa-wikipedia-w",
}

SPOTIFY_DEFINITION = {
    "key_types": {
        "track": {
            "entities": ["songs"],
            "fields": ["id"],
            "url": "https://open.spotify.com/track/{id}",
        },
        "artist": {
            "entities": ["artists"],
            "fields": ["id"],
            "url": "https://open.spotify.com/artist/{id}",
        },
    },
    "icon": "fa-brands fa-spotify",
}

SPOTIFY_TRACK_DEFINITION = {
    "key_types": {
        "track": SPOTIFY_DEFINITION["key_types"]["track"],
    },
    "icon": "fa-brands fa-spotify",
}

SPOTIFY_ARTIST_DEFINITION = {
    "key_types": {
        "artist": SPOTIFY_DEFINITION["key_types"]["artist"],
    },
    "icon": "fa-brands fa-spotify",
}

# The track of Spotify with another url, as a module that links the Spanish page would declare it
OTHER_SPOTIFY_TRACK_DEFINITION = {
    "key_types": {
        "track": {
            "entities": ["songs"],
            "fields": ["id"],
            "url": "https://open.spotify.com/intl-es/track/{id}",
        },
    },
    "icon": "fa-brands fa-spotify",
}

LOCAL_DEFINITION = {
    "key_types": {
        "id": {
            "entities": ["songs"],
            "fields": ["md5"],
        },
    },
}

# A module with the class of the test, declaring the keys it is given; with_methods tells whether it builds and reads ids
MODULE_CODE = """from ov_radio.modules.module import Module


class Fake(Module):
    EXTERNAL_KEYS = {keys!r}
"""

METHODS_CODE = """
    def build_external_id(self, provider, key_type, values):
        return values["id"]

    def read_external_id(self, provider, key_type, external_id):
        return {{"id": external_id}}
"""


def write_module(name: str, keys: dict, with_methods: bool = True, priority: int = DEFAULT_PRIORITY) -> None:
    folder = MODULES_DIR / name
    folder.mkdir(parents=True)
    (folder / "__init__.py").write_text("", encoding="utf-8")
    manifest = f'name = "{name}"\nversion = "1.0.0"\nentry = "fake:Fake"\npriority = {priority}\n'
    (folder / "manifest.toml").write_text(manifest, encoding="utf-8")
    code = MODULE_CODE.format(keys=keys)
    if with_methods:
        code = code + METHODS_CODE.format()
    (folder / "fake.py").write_text(code, encoding="utf-8")


class WikipediaModule(Module):
    # A module that writes the Wikipedia ids as language:title, as the wikidata module does
    EXTERNAL_KEYS = {
        "wikipedia.org": WIKIPEDIA_DEFINITION,
    }

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        return values["language"] + ":" + values["title"]

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        language, _, title = external_id.partition(":")
        return {
            "language": language,
            "title": title,
        }


class YoutubeModule(Module):
    EXTERNAL_KEYS = {
        "youtube.com": YOUTUBE_DEFINITION,
    }


class LocalModule(Module):
    EXTERNAL_KEYS = {
        "local": LOCAL_DEFINITION,
    }


class TestExternalKey(unittest.TestCase):

    def test_the_url_is_built_from_the_values_of_a_key_type(self) -> None:
        wikipedia = ExternalKey("wikipedia.org", WIKIPEDIA_DEFINITION)
        values = {
            "language": "es",
            "title": "Star_Wars:_Episodio_IV",
        }
        self.assertEqual(wikipedia.build_external_url("id", values), "https://es.wikipedia.org/wiki/Star_Wars:_Episodio_IV")
        spotify = ExternalKey("spotify.com", SPOTIFY_DEFINITION)
        self.assertEqual(
            spotify.build_external_url("track", {"id": "4uLU6hMCjMI75M1A2tKUQC"}),
            "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
        )
        local = ExternalKey("local", LOCAL_DEFINITION)
        self.assertIsNone(local.build_external_url("id", {"md5": "0123456789abcdef0123456789abcdef"}))

    def test_a_key_type_is_for_the_entities_it_declares(self) -> None:
        spotify = ExternalKey("spotify.com", SPOTIFY_DEFINITION)
        self.assertTrue(spotify.is_for_entity("track", "songs"))
        self.assertFalse(spotify.is_for_entity("track", "artists"))
        self.assertTrue(spotify.is_for_entity("artist", "artists"))

    def test_a_definition_without_key_types_is_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "External key example.com has no key_types"):
            ExternalKey("example.com", {"key_types": {}})
        with self.assertRaisesRegex(ValueError, "External key example.com has no key_types"):
            ExternalKey("example.com", {})

    def test_a_key_type_without_entities_or_with_an_unknown_one_is_refused(self) -> None:
        definition = {"key_types": {"id": {"fields": ["id"]}}}
        with self.assertRaisesRegex(ValueError, "key type id needs a non-empty list of entities"):
            ExternalKey("example.com", definition)
        definition = {"key_types": {"id": {"entities": [], "fields": ["id"]}}}
        with self.assertRaisesRegex(ValueError, "key type id needs a non-empty list of entities"):
            ExternalKey("example.com", definition)
        definition = {"key_types": {"id": {"entities": ["playlists"], "fields": ["id"]}}}
        with self.assertRaisesRegex(ValueError, "has the unknown entity playlists"):
            ExternalKey("example.com", definition)

    def test_a_key_type_without_fields_is_refused(self) -> None:
        definition = {"key_types": {"id": {"entities": ["songs"], "fields": []}}}
        with self.assertRaisesRegex(ValueError, "key type id needs a non-empty list of fields"):
            ExternalKey("example.com", definition)

    def test_a_url_with_a_placeholder_that_is_no_field_is_refused(self) -> None:
        definition = {
            "key_types": {
                "id": {
                    "entities": ["songs"],
                    "fields": ["id"],
                    "url": "https://a.example/{nope}",
                },
            },
        }
        with self.assertRaisesRegex(ValueError, "url placeholder nope that is no field"):
            ExternalKey("example.com", definition)

    def test_the_key_types_of_another_declaration_are_added_and_its_own_kept(self) -> None:
        key = ExternalKey("spotify.com", SPOTIFY_TRACK_DEFINITION)
        key.add_key_types(ExternalKey("spotify.com", SPOTIFY_ARTIST_DEFINITION))
        key.add_key_types(ExternalKey("spotify.com", OTHER_SPOTIFY_TRACK_DEFINITION))
        self.assertEqual(list(key.key_types), ["track", "artist"])
        self.assertEqual(key.key_types["track"]["url"], "https://open.spotify.com/track/{id}")

    def test_a_key_type_declared_in_another_way_is_found_and_the_key_is_serialized(self) -> None:
        first = ExternalKey("spotify.com", SPOTIFY_DEFINITION)
        same = ExternalKey("spotify.com", SPOTIFY_TRACK_DEFINITION)
        other_track = ExternalKey("spotify.com", OTHER_SPOTIFY_TRACK_DEFINITION)
        self.assertIsNone(first.find_different_key_type(same))
        self.assertEqual(first.find_different_key_type(other_track), "track")
        self.assertEqual(first.serialize_external_key(), {
            "name": "spotify.com",
            "icon": "fa-brands fa-spotify",
            "key_types": {
                "track": {
                    "entities": ["songs"],
                    "fields": ["id"],
                    "url": "https://open.spotify.com/track/{id}",
                },
                "artist": {
                    "entities": ["artists"],
                    "fields": ["id"],
                    "url": "https://open.spotify.com/artist/{id}",
                },
            },
        })


class TestExternalKeyRegistry(unittest.TestCase):

    def setUp(self) -> None:
        shutil.rmtree(MODULES_DIR, ignore_errors=True)
        MODULES_DIR.mkdir(parents=True)
        # The fake modules are imported again in each test: their earlier imports must not stay cached
        for module_name in list(sys.modules):
            if module_name.startswith(f"{PARENT_PACKAGE}.key"):
                del sys.modules[module_name]
        self.registry = ModuleRegistry()

    def load(self) -> None:
        self.registry.load_modules(MODULES_DIR)

    def test_a_module_with_a_wrong_key_fails_and_its_keys_are_not_listed(self) -> None:
        write_module("keygood", {"youtube.com": YOUTUBE_DEFINITION})
        write_module("keybad", {"wikipedia.org": {"key_types": {}}})
        with self.assertLogs("ov_radio.modules", level="ERROR"):
            self.load()
        bad = self.registry.modules_by_name["keybad"]
        self.assertEqual(bad.state, "error")
        self.assertIsNone(bad.instance)
        self.assertEqual(bad.error, "External key wikipedia.org has no key_types")
        self.assertEqual([key.name for key in self.registry.list_external_keys()], ["youtube.com"])

    def test_a_module_that_declares_keys_without_building_and_reading_ids_fails(self) -> None:
        write_module("keynomethods", {"youtube.com": YOUTUBE_DEFINITION}, with_methods=False)
        with self.assertLogs("ov_radio.modules", level="ERROR"):
            self.load()
        loaded = self.registry.modules_by_name["keynomethods"]
        self.assertEqual(loaded.state, "error")
        self.assertIsNone(loaded.instance)
        self.assertEqual(loaded.error, "Module keynomethods declares EXTERNAL_KEYS but does not override build_external_id")
        self.assertEqual(self.registry.list_external_keys(), [])

    def test_a_module_after_one_that_declares_the_key_with_another_icon_fails_alone(self) -> None:
        write_module("keyone", {"spotify.com": SPOTIFY_DEFINITION})
        write_module("keytwo", {"spotify.com": dict(SPOTIFY_DEFINITION, icon="fa-solid fa-music")})
        with self.assertLogs("ov_radio.modules", level="ERROR"):
            self.load()
        self.assertEqual(self.registry.modules_by_name["keyone"].state, "loaded")
        loaded = self.registry.modules_by_name["keytwo"]
        self.assertEqual(loaded.state, "error")
        self.assertEqual(loaded.error, "External key spotify.com is declared with another icon by keyone")
        self.assertIsNone(loaded.instance)
        self.assertEqual(self.registry.find_external_key("spotify.com").icon, "fa-brands fa-spotify")

    def test_a_module_after_one_that_declares_a_key_type_in_another_way_fails_with_all_its_keys(self) -> None:
        write_module("keyone", {"spotify.com": SPOTIFY_DEFINITION})
        write_module("keytwo", {"youtube.com": YOUTUBE_DEFINITION, "spotify.com": OTHER_SPOTIFY_TRACK_DEFINITION})
        with self.assertLogs("ov_radio.modules", level="ERROR"):
            self.load()
        self.assertEqual(self.registry.modules_by_name["keyone"].state, "loaded")
        loaded = self.registry.modules_by_name["keytwo"]
        self.assertEqual(loaded.state, "error")
        self.assertEqual(loaded.error, "External key spotify.com key type track is declared differently by keyone")
        track = self.registry.find_external_key("spotify.com").key_types["track"]
        self.assertEqual(track["url"], "https://open.spotify.com/track/{id}")
        self.assertEqual([key.name for key in self.registry.list_external_keys()], ["spotify.com"])

    def test_the_module_that_stays_is_the_first_by_priority_and_then_by_name(self) -> None:
        write_module("keyone", {"spotify.com": OTHER_SPOTIFY_TRACK_DEFINITION}, priority=120)
        write_module("keytwo", {"spotify.com": SPOTIFY_DEFINITION})
        with self.assertLogs("ov_radio.modules", level="ERROR"):
            self.load()
        self.assertEqual(self.registry.modules_by_name["keytwo"].state, "loaded")
        self.assertEqual(
            self.registry.modules_by_name["keyone"].error,
            "External key spotify.com key type track is declared differently by keytwo",
        )

    def test_each_module_declares_its_own_key_types_and_the_key_has_them_all(self) -> None:
        write_module("keyone", {"spotify.com": SPOTIFY_TRACK_DEFINITION})
        write_module("keytwo", {"spotify.com": SPOTIFY_ARTIST_DEFINITION})
        self.load()
        self.assertEqual(self.registry.modules_by_name["keyone"].state, "loaded")
        self.assertEqual(self.registry.modules_by_name["keytwo"].state, "loaded")
        self.assertEqual(list(self.registry.find_external_key("spotify.com").key_types), ["track", "artist"])
        self.assertTrue(self.registry.has_external_key_for_entity("spotify.com", "artist", "artists"))
        self.assertEqual(self.registry.find_external_key_module("spotify.com").name, "keyone")
        self.assertEqual(self.registry.find_external_id_module("spotify.com", "track").name, "keyone")
        self.assertEqual(self.registry.find_external_id_module("spotify.com", "artist").name, "keytwo")

    def test_a_song_is_declared_by_a_module_only_with_a_key_type_the_module_declares(self) -> None:
        write_module("keyone", {"youtube.com": YOUTUBE_DEFINITION})
        self.load()
        module = self.registry.find_module("keyone")
        video = SongExternalId(provider="youtube.com", key_type="id", external_id="dQw4w9WgXcQ")
        other_type = SongExternalId(provider="youtube.com", key_type="other", external_id="dQw4w9WgXcQ")
        self.assertTrue(self.registry.has_declared_external_id([video], [module]))
        self.assertFalse(self.registry.has_declared_external_id([other_type], [module]))

    def test_the_same_key_declared_the_same_way_is_shared(self) -> None:
        write_module("keyone", {"spotify.com": SPOTIFY_DEFINITION})
        write_module("keytwo", {"spotify.com": dict(SPOTIFY_DEFINITION)})
        self.load()
        self.assertEqual(self.registry.modules_by_name["keyone"].state, "loaded")
        self.assertEqual(self.registry.modules_by_name["keytwo"].state, "loaded")
        track = self.registry.find_external_key("spotify.com").key_types["track"]
        self.assertEqual(track["url"], "https://open.spotify.com/track/{id}")
        self.assertEqual(len(self.registry.list_external_keys()), 1)

    def test_the_ids_are_built_and_read_by_the_module_that_declares_the_provider(self) -> None:
        write_module("keyone", {"youtube.com": YOUTUBE_DEFINITION})
        self.load()
        self.assertEqual(self.registry.build_external_id("youtube.com", "id", {"id": "dQw4w9WgXcQ"}), "dQw4w9WgXcQ")
        self.assertEqual(self.registry.read_external_id("youtube.com", "id", "dQw4w9WgXcQ"), {"id": "dQw4w9WgXcQ"})

    def test_an_id_of_a_provider_no_module_declares_is_a_lookup_error(self) -> None:
        write_module("keyone", {"youtube.com": YOUTUBE_DEFINITION})
        self.load()
        with self.assertRaisesRegex(LookupError, "No module declares the external key spotify.com"):
            self.registry.build_external_id("spotify.com", "track", {"id": "x"})
        with self.assertRaisesRegex(LookupError, "No module declares the external key spotify.com"):
            self.registry.read_external_id("spotify.com", "track", "x")

    def test_an_id_of_a_key_type_the_key_does_not_have_is_a_value_error(self) -> None:
        write_module("keyone", {"youtube.com": YOUTUBE_DEFINITION})
        self.load()
        with self.assertRaisesRegex(ValueError, "The external key youtube.com has no key type track"):
            self.registry.build_external_id("youtube.com", "track", {"id": "x"})
        with self.assertRaisesRegex(ValueError, "The external key youtube.com has no key type track"):
            self.registry.read_external_id("youtube.com", "track", "x")

    def test_a_key_type_is_for_an_entity_only_when_a_loaded_module_declares_it(self) -> None:
        write_module("keyone", {"spotify.com": SPOTIFY_DEFINITION})
        self.load()
        self.assertTrue(self.registry.has_external_key_for_entity("spotify.com", "track", "songs"))
        self.assertFalse(self.registry.has_external_key_for_entity("spotify.com", "track", "albums"))
        self.assertFalse(self.registry.has_external_key_for_entity("spotify.com", "album", "albums"))
        self.assertFalse(self.registry.has_external_key_for_entity("youtube.com", "id", "songs"))

    def test_the_module_of_a_key_is_the_first_one_that_declares_it(self) -> None:
        write_module("keyone", {"youtube.com": YOUTUBE_DEFINITION})
        write_module("keytwo", {"youtube.com": YOUTUBE_DEFINITION})
        self.load()
        self.assertEqual(self.registry.find_external_key_module("youtube.com").name, "keyone")
        with self.assertRaisesRegex(LookupError, "No module declares the external key spotify.com"):
            self.registry.find_external_key_module("spotify.com")


class TestExternalKeyController(HttpTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.log_in_with("manager", [Permission.LIBRARY_VIEW, Permission.LIBRARY_EDIT])

    async def test_the_list_answers_the_keys_in_their_order(self) -> None:
        keys = {
            "youtube.com": ExternalKey("youtube.com", YOUTUBE_DEFINITION),
            "local": ExternalKey("local", LOCAL_DEFINITION),
        }
        self.add_module("youtube", YoutubeModule())
        self.add_module("local", LocalModule())
        with patch.dict(get_module_registry().external_keys_by_name, keys, clear=True):
            response = await self.client.request("QUERY", "/external-keys/list", json={})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [
            {
                "name": "youtube.com",
                "icon": "fa-brands fa-youtube",
                "module": "youtube",
                "key_types": {
                    "id": {
                        "entities": ["songs"],
                        "fields": ["id"],
                        "url": "https://www.youtube.com/watch?v={id}",
                        "module": "youtube",
                    },
                },
            },
            {
                "name": "local",
                "icon": None,
                "module": "local",
                "key_types": {
                    "id": {
                        "entities": ["songs"],
                        "fields": ["md5"],
                        "url": None,
                        "module": "local",
                    },
                },
            },
        ])

    async def save_artist_with(self, external_ids: list[dict]) -> dict:
        item = {
            "name": "Elvis",
            "external_ids": external_ids,
        }
        keys = {"wikipedia.org": ExternalKey("wikipedia.org", WIKIPEDIA_DEFINITION)}
        self.add_module("wikipedia", WikipediaModule())
        with patch.dict(get_module_registry().external_keys_by_name, keys, clear=True):
            response = await self.client.post("/artists/save", json=[item])
            self.assertEqual(response.status_code, 200, msg=response.text)
            found = await self.client.request("QUERY", "/artists/find", json={"ids": [response.json()[0]["id"]]})
        self.assertEqual(found.status_code, 200, msg=found.text)
        return found.json()[0]

    async def test_values_are_built_into_the_id_on_save_and_come_back_with_url_and_editable(self) -> None:
        saved = await self.save_artist_with([{
            "provider": "wikipedia.org",
            "key_type": "id",
            "values": {"language": "es", "title": "Elvis_Presley"},
            "source": "manual",
        }])
        self.assertEqual(saved["external_ids"][0]["external_id"], "es:Elvis_Presley")
        self.assertEqual(saved["external_ids"][0]["values"], {"language": "es", "title": "Elvis_Presley"})
        self.assertEqual(saved["external_ids"][0]["url"], "https://es.wikipedia.org/wiki/Elvis_Presley")
        self.assertTrue(saved["external_ids"][0]["editable"])

    async def test_a_row_of_a_provider_no_module_declares_passes_untouched_and_is_not_editable(self) -> None:
        saved = await self.save_artist_with([{
            "provider": "discogs.com",
            "key_type": "artist",
            "external_id": "123",
            "source": "manual",
        }])
        self.assertEqual(saved["external_ids"][0]["external_id"], "123")
        self.assertIsNone(saved["external_ids"][0]["values"])
        self.assertIsNone(saved["external_ids"][0]["url"])
        self.assertFalse(saved["external_ids"][0]["editable"])

    async def test_a_row_with_the_id_is_saved_as_it_comes_and_the_extra_keys_are_dropped(self) -> None:
        saved = await self.save_artist_with([{
            "provider": "wikipedia.org",
            "key_type": "id",
            "external_id": "en:Elvis_Presley",
            "source": "manual",
            "values": None,
            "url": "https://ignored.example",
            "editable": False,
        }])
        self.assertEqual(saved["external_ids"][0]["external_id"], "en:Elvis_Presley")
        self.assertEqual(saved["external_ids"][0]["url"], "https://en.wikipedia.org/wiki/Elvis_Presley")
        self.assertTrue(saved["external_ids"][0]["editable"])

    async def test_values_of_a_key_type_that_is_not_for_the_entity_are_refused(self) -> None:
        item = {
            "name": "Elvis",
            "external_ids": [{
                "provider": "spotify.com",
                "key_type": "track",
                "values": {"id": "4uLU6hMCjMI75M1A2tKUQC"},
                "source": "manual",
            }],
        }
        keys = {"spotify.com": ExternalKey("spotify.com", SPOTIFY_DEFINITION)}
        with patch.dict(get_module_registry().external_keys_by_name, keys, clear=True):
            response = await self.client.post("/artists/save", json=[item])
        self.assertEqual(response.status_code, 422, msg=response.text)


if __name__ == "__main__":
    unittest.main()
