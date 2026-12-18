from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.modules.module import Module
from ov_radio.services.crud.setting_service import SettingService

from .tagging.wikidata_tagger import WikidataTagger


class WikidataModule(Module):
    # Completes the artists and albums of MusicBrainz with their links, gives genres and photos to them
    EXTERNAL_KEYS = {
        "wikidata.org": {
            "patterns": [
                "^https?://(?:www\\.)?wikidata\\.org/wiki/(?P<id>Q[0-9]+)$",
            ],
            "url": "https://www.wikidata.org/wiki/{id}",
            "icon": "fa-solid fa-barcode",
        },
        "wikipedia.org": {
            "patterns": [
                "^https?://(?P<language>[a-z][a-z0-9-]*)\\.wikipedia\\.org/wiki/(?P<title>.+)$",
            ],
            "url": "https://{language}.wikipedia.org/wiki/{title}",
            "icon": "fa-brands fa-wikipedia-w",
        },
        "spotify.com": {
            "patterns": [
                "^https?://open\\.spotify\\.com/(?:intl-[a-z-]+/)?(?P<kind>track|album|artist)/(?P<id>[0-9A-Za-z]{22})(?:[/?#].*)?$",
            ],
            "url": "https://open.spotify.com/{kind}/{id}",
            "icon": "fa-brands fa-spotify",
        },
        "official_website": {
            "patterns": [
                "^(?P<url>https?://.+)$",
            ],
            "url": "{url}",
            "icon": "fa-solid fa-globe",
        },
    }

    # region Module

    async def register_module_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(self.name + ".contact", "string", None, {})

    async def process_songs(
        self,
        song_ids: list[int],
        session: AsyncSession,
        settings: dict[str, Any],
    ) -> dict[int, str]:
        tagger = WikidataTagger(self.name, self.version, self.get_work_dir())
        return await tagger.tag_songs(song_ids, session, settings)

    # endregion
