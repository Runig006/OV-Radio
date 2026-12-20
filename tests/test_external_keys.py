from ov_radio.testing.test_environment import TEMP_DIR  # noqa: F401

import shutil
import sys
import unittest
from unittest.mock import patch

from ov_radio.models.user import Permission
from ov_radio.modules.access.external_key import ExternalKey
from ov_radio.modules.module_registry import PARENT_PACKAGE, ModuleRegistry, get_module_registry
from ov_radio.testing.http_test_case import HttpTestCase

# Fake modules written as folders, loaded by a registry of their own
MODULES_DIR = TEMP_DIR / "external-key-modules"

YOUTUBE_DEFINITION = {
    "patterns": [
        "^https?://(?:www\\.|m\\.|music\\.)?youtube\\.com/watch\\?(?:.*&)?v=(?P<id>[A-Za-z0-9_-]{11})(?:[&#].*)?$",
        "^https?://youtu\\.be/(?P<id>[A-Za-z0-9_-]{11})(?:[/?#].*)?$",
        "^https?://(?:www\\.)?youtube\\.com/shorts/(?P<id>[A-Za-z0-9_-]{11})(?:[/?#].*)?$",
    ],
    "url": "https://www.youtube.com/watch?v={id}",
    "icon": "fa-brands fa-youtube",
}

WIKIPEDIA_DEFINITION = {
    "patterns": ["^https?://(?P<language>[a-z][a-z0-9-]*)\\.wikipedia\\.org/wiki/(?P<title>.+)$"],
    "url": "https://{language}.wikipedia.org/wiki/{title}",
    "icon": "fa-brands fa-wikipedia-w",
}

SPOTIFY_DEFINITION = {
    "patterns": ["^https?://open\\.spotify\\.com/(?:intl-[a-z-]+/)?(?P<kind>track|album|artist)/(?P<id>[0-9A-Za-z]{22})(?:[/?#].*)?$"],
    "url": "https://open.spotify.com/{kind}/{id}",
    "icon": "fa-brands fa-spotify",
}

# A module with the class of the test, declaring the keys it is given
MODULE_CODE = """from ov_radio.modules.module import Module


class Fake(Module):
    EXTERNAL_KEYS = {keys!r}
"""


def write_module(name: str, keys: dict) -> None:
    folder = MODULES_DIR / name
    folder.mkdir(parents=True)
    (folder / "__init__.py").write_text("", encoding="utf-8")
    manifest = f'name = "{name}"\nversion = "1.0.0"\nentry = "fake:Fake"\n'
    (folder / "manifest.toml").write_text(manifest, encoding="utf-8")
    (folder / "fake.py").write_text(MODULE_CODE.format(keys=keys), encoding="utf-8")


class TestExternalKey(unittest.TestCase):

    def test_a_url_is_parsed_by_the_first_pattern_that_matches(self) -> None:
        key = ExternalKey("youtube.com", YOUTUBE_DEFINITION)
        self.assertEqual(key.parse_external_id("https://youtu.be/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertEqual(key.parse_external_id("https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=5"), "dQw4w9WgXcQ")
        self.assertEqual(key.parse_external_id("https://www.youtube.com/shorts/dQw4w9WgXcQ"), "dQw4w9WgXcQ")
        self.assertIsNone(key.parse_external_id("https://vimeo.com/1"))

    def test_the_last_value_keeps_its_colons_when_split_and_built(self) -> None:
        key = ExternalKey("wikipedia.org", WIKIPEDIA_DEFINITION)
        external_id = key.parse_external_id("https://es.wikipedia.org/wiki/Star_Wars:_Episodio_IV")
        self.assertEqual(external_id, "es:Star_Wars:_Episodio_IV")
        self.assertEqual(key.split_external_id(external_id), {"language": "es", "title": "Star_Wars:_Episodio_IV"})
        self.assertEqual(key.build_external_id({"language": "es", "title": "Star_Wars:_Episodio_IV"}), external_id)

    def test_a_colon_in_a_value_that_is_not_last_is_refused(self) -> None:
        key = ExternalKey("wikipedia.org", WIKIPEDIA_DEFINITION)
        with self.assertRaisesRegex(ValueError, "has a colon in language"):
            key.build_external_id({"language": "e:s", "title": "Band"})

    def test_an_id_with_fewer_colons_than_groups_is_refused(self) -> None:
        key = ExternalKey("wikipedia.org", WIKIPEDIA_DEFINITION)
        with self.assertRaisesRegex(ValueError, "fewer than 1 colons"):
            key.split_external_id("es")

    def test_the_url_is_rebuilt_from_the_id(self) -> None:
        wikipedia = ExternalKey("wikipedia.org", WIKIPEDIA_DEFINITION)
        self.assertEqual(
            wikipedia.build_external_url("es:Star_Wars:_Episodio_IV"),
            "https://es.wikipedia.org/wiki/Star_Wars:_Episodio_IV",
        )
        spotify = ExternalKey("spotify.com", SPOTIFY_DEFINITION)
        self.assertEqual(
            spotify.build_external_url("track:4uLU6hMCjMI75M1A2tKUQC"),
            "https://open.spotify.com/track/4uLU6hMCjMI75M1A2tKUQC",
        )
        local = ExternalKey("local", {"patterns": ["^(?P<md5>[0-9a-f]{32})$"]})
        self.assertIsNone(local.build_external_url("0123456789abcdef0123456789abcdef"))

    def test_a_definition_with_different_groups_is_refused(self) -> None:
        definition = {
            "patterns": [
                "^https://a\\.example/(?P<id>[0-9]+)$",
                "^https://b\\.example/(?P<other>[0-9]+)$",
            ],
        }
        with self.assertRaisesRegex(ValueError, "different groups"):
            ExternalKey("example.com", definition)

    def test_a_url_with_an_unknown_placeholder_is_refused(self) -> None:
        definition = {
            "patterns": ["^https://a\\.example/(?P<id>[0-9]+)$"],
            "url": "https://a.example/{nope}",
        }
        with self.assertRaisesRegex(ValueError, "unknown placeholder nope"):
            ExternalKey("example.com", definition)

    def test_other_invalid_definitions_are_refused(self) -> None:
        with self.assertRaisesRegex(ValueError, "has no patterns"):
            ExternalKey("example.com", {"patterns": []})
        with self.assertRaisesRegex(ValueError, "does not compile"):
            ExternalKey("example.com", {"patterns": ["^(?P<id>[0-9+$"]})
        with self.assertRaisesRegex(ValueError, "without named groups"):
            ExternalKey("example.com", {"patterns": ["^https://a\\.example/[0-9]+$"]})

    def test_the_same_definition_is_recognised_and_serialized(self) -> None:
        first = ExternalKey("spotify.com", SPOTIFY_DEFINITION)
        second = ExternalKey("spotify.com", dict(SPOTIFY_DEFINITION))
        other_icon = ExternalKey("spotify.com", dict(SPOTIFY_DEFINITION, icon="fa-solid fa-music"))
        self.assertTrue(first.has_same_definition(second))
        self.assertFalse(first.has_same_definition(other_icon))
        self.assertEqual(first.serialize_external_key(), {
            "name": "spotify.com",
            "groups": ["kind", "id"],
            "url": "https://open.spotify.com/{kind}/{id}",
            "icon": "fa-brands fa-spotify",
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
        write_module("keybad", {"wikipedia.org": {"patterns": []}})
        with self.assertLogs("ov_radio.modules", level="ERROR"):
            self.load()
        bad = self.registry.modules_by_name["keybad"]
        self.assertEqual(bad.state, "error")
        self.assertIsNone(bad.instance)
        self.assertEqual(bad.error, "External key wikipedia.org has no patterns")
        self.assertEqual([key.name for key in self.registry.list_external_keys()], ["youtube.com"])

    def test_the_same_key_declared_differently_switches_both_modules_off(self) -> None:
        write_module("keyone", {"spotify.com": SPOTIFY_DEFINITION})
        write_module("keytwo", {"spotify.com": dict(SPOTIFY_DEFINITION, icon="fa-solid fa-music")})
        with self.assertLogs("ov_radio.modules", level="ERROR"):
            self.load()
        message = "External key spotify.com is declared differently by keyone and keytwo"
        for name in ("keyone", "keytwo"):
            loaded = self.registry.modules_by_name[name]
            self.assertEqual(loaded.state, "error")
            self.assertEqual(loaded.error, message)
            self.assertIsNone(loaded.instance)
        with self.assertRaisesRegex(LookupError, "No module declares the external key spotify.com"):
            self.registry.find_external_key("spotify.com")

    def test_the_same_key_declared_the_same_way_is_shared(self) -> None:
        write_module("keyone", {"spotify.com": SPOTIFY_DEFINITION})
        write_module("keytwo", {"spotify.com": dict(SPOTIFY_DEFINITION)})
        self.load()
        self.assertEqual(self.registry.modules_by_name["keyone"].state, "loaded")
        self.assertEqual(self.registry.modules_by_name["keytwo"].state, "loaded")
        self.assertEqual(self.registry.find_external_key("spotify.com").url, "https://open.spotify.com/{kind}/{id}")
        self.assertEqual(len(self.registry.list_external_keys()), 1)


class TestExternalKeyController(HttpTestCase):

    async def asyncSetUp(self) -> None:
        await super().asyncSetUp()
        await self.log_in_with("viewer", [Permission.LIBRARY_VIEW])

    async def test_the_list_answers_the_keys_in_their_order(self) -> None:
        keys = {
            "youtube.com": ExternalKey("youtube.com", YOUTUBE_DEFINITION),
            "local": ExternalKey("local", {"patterns": ["^(?P<md5>[0-9a-f]{32})$"]}),
        }
        with patch.dict(get_module_registry().external_keys_by_name, keys, clear=True):
            response = await self.client.request("QUERY", "/external-keys/list", json={})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json(), [
            {
                "name": "youtube.com",
                "groups": ["id"],
                "url": "https://www.youtube.com/watch?v={id}",
                "icon": "fa-brands fa-youtube",
            },
            {
                "name": "local",
                "groups": ["md5"],
                "url": None,
                "icon": None,
            },
        ])


if __name__ == "__main__":
    unittest.main()
