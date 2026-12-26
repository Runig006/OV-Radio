from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.modules.songs.processed_songs import ProcessedSongs
from ov_radio.services.crud.setting_service import SettingService

from .tagging.wikidata_tagger import WikidataTagger


class WikidataModule(Module):
    # Completes the artists and albums of MusicBrainz with their links, gives genres and photos to them
    REQUIRES = ("musicbrainz.org",)
    EXTERNAL_KEYS = {
        "wikidata.org": {
            "key_types": {
                "id": {
                    "entities": ["artists", "albums"],
                    "fields": ["id"],
                    "url": "https://www.wikidata.org/wiki/{id}",
                },
            },
            "icon": "fa-solid fa-barcode",
        },
        "wikipedia.org": {
            "key_types": {
                "id": {
                    "entities": ["artists", "albums"],
                    "fields": ["language", "title"],
                    "url": "https://{language}.wikipedia.org/wiki/{title}",
                },
            },
            "icon": "fa-brands fa-wikipedia-w",
        },
        "spotify.com": {
            "key_types": {
                "track": {
                    "entities": ["songs"],
                    "fields": ["id"],
                    "url": "https://open.spotify.com/track/{id}",
                },
                "album": {
                    "entities": ["albums"],
                    "fields": ["id"],
                    "url": "https://open.spotify.com/album/{id}",
                },
                "artist": {
                    "entities": ["artists"],
                    "fields": ["id"],
                    "url": "https://open.spotify.com/artist/{id}",
                },
            },
            "icon": "fa-brands fa-spotify",
        },
        "official_website": {
            "key_types": {
                "id": {
                    "entities": ["artists"],
                    "fields": ["url"],
                    "url": "{url}",
                },
            },
            "icon": "fa-solid fa-globe",
        },
    }

    # region Module

    def build_external_id(self, provider: str, key_type: str, values: dict[str, str]) -> str:
        # A Wikipedia page is "language:title"; every other id is one plain value
        if provider == "wikipedia.org":
            return values["language"] + ":" + values["title"]
        if provider == "official_website":
            return values["url"]
        return values["id"]

    def read_external_id(self, provider: str, key_type: str, external_id: str) -> dict[str, str]:
        if provider == "wikipedia.org":
            language, _, title = external_id.partition(":")
            return {
                "language": language,
                "title": title,
            }
        if provider == "official_website":
            return {"url": external_id}
        return {"id": external_id}

    async def register_module_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(self.name + ".contact", "string", None, {})

    async def process_songs(self, song_ids: list[int], context: ModuleContext) -> ProcessedSongs:
        tagger = WikidataTagger(self.name, self.version, self.get_work_dir())
        failed = await tagger.tag_songs(song_ids, context.session, context.settings)
        return ProcessedSongs(failed=failed, merged={})

    # endregion
