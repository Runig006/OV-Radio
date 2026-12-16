from pathlib import Path


class FakeDownloader:
    # What BinaryFetcher downloads with, in a test: writes the same bytes for every url, or raises the error it was given.
    # It remembers the urls it was asked for.
    def __init__(self, content: bytes = b"", error: Exception | None = None) -> None:
        self.content = content
        self.error = error
        self.urls: list[str] = []

    async def download_file(self, url: str, destination: Path) -> None:
        self.urls.append(url)
        if self.error is not None:
            raise self.error
        destination.write_bytes(self.content)
