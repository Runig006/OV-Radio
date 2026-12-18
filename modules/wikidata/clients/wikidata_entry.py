from typing import Any

# Providers of which an entry keeps only the first value
SINGLE_PROVIDERS = ("spotify.com", "official_website")


class WikidataEntry:
    # What Wikidata says of one MusicBrainz artist or album

    def __init__(self) -> None:
        self.external_ids: list[dict[str, Any]] = []
        self.genres: list[str] = []
        self.picture_url: str | None = None

    def add_external_id(self, provider: str, external_id: str, extras: dict[str, Any]) -> None:
        for existing in self.external_ids:
            if existing["provider"] != provider:
                continue
            if provider in SINGLE_PROVIDERS:
                return
            if existing["external_id"] == external_id:
                return
        self.external_ids.append(
            {
                "provider": provider,
                "external_id": external_id,
                "extras": extras,
            }
        )

    def add_genre(self, genre: str) -> None:
        if genre not in self.genres:
            self.genres.append(genre)
