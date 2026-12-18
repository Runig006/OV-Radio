from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.modules.module import Module
from ov_radio.services.crud.setting_service import SettingService

from .clients.request_pacer import RequestPacer
from .tagging.pack_tagger import PackTagger

# MusicBrainz allows one request per second
REQUEST_INTERVAL_SECONDS = 1.2


class MusicbrainzModule(Module):
    # Identifies the songs with their MusicBrainz recording
    EXTERNAL_KEYS = {
        "musicbrainz.org": {
            "patterns": [
                "^https?://(?:www\\.)?musicbrainz\\.org/(?P<kind>recording|release-group|release|artist|genre)/(?P<id>[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12})(?:[/?#].*)?$",
            ],
            "url": "https://musicbrainz.org/{kind}/{id}",
        },
        "spotify.com": {
            "patterns": [
                "^https?://open\\.spotify\\.com/(?:intl-[a-z-]+/)?(?P<kind>track|album|artist)/(?P<id>[0-9A-Za-z]{22})(?:[/?#].*)?$",
            ],
            "url": "https://open.spotify.com/{kind}/{id}",
            "icon": "fa-brands fa-spotify",
        },
        "youtube.com": {
            "patterns": [
                "^https?://(?:www\\.|m\\.|music\\.)?youtube\\.com/watch\\?(?:.*&)?v=(?P<id>[A-Za-z0-9_-]{11})(?:[&#].*)?$",
                "^https?://youtu\\.be/(?P<id>[A-Za-z0-9_-]{11})(?:[/?#].*)?$",
                "^https?://(?:www\\.)?youtube\\.com/shorts/(?P<id>[A-Za-z0-9_-]{11})(?:[/?#].*)?$",
            ],
            "url": "https://www.youtube.com/watch?v={id}",
            "icon": "fa-brands fa-youtube",
        },
    }

    def __init__(self) -> None:
        # Lives as long as the module, so the requests of all the packs keep the interval
        self.pacer = RequestPacer(REQUEST_INTERVAL_SECONDS)

    # region Module

    async def register_module_settings(self, setting_service: SettingService) -> None:
        await setting_service.register(self.name + ".contact", "string", None, {})
        await setting_service.register(self.name + ".merge_songs", "bool", True, {})

    async def process_songs(
        self,
        song_ids: list[int],
        session: AsyncSession,
        settings: dict[str, Any],
    ) -> dict[int, str]:
        tagger = PackTagger(self.name, self.version, self.module_comments, self.pacer)
        return await tagger.tag_pack(song_ids, session, settings)

    # endregion
