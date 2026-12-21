from pathlib import Path

from ov_radio.models.song import Song

# What the fake appends to a file each time it writes the tags
TAGS_MARK = b"|TAGS|"


class FakeOpusTags:
    # Stands in for OpusTags where the test files are not Opus: "writing" appends a mark to the file, so a test can see
    # that it happened, where and how often. mark False leaves the content alone, fail makes every write raise.
    def __init__(self, fail: bool = False, mark: bool = True) -> None:
        self.fail = fail
        self.mark = mark
        self.written: list[tuple[str, list[tuple[str, str]]]] = []

    def build_comments(self, song: Song, cover: bytes | None) -> list[tuple[str, str]]:
        return [("TITLE", song.title)]

    def write(self, path: Path, comments: list[tuple[str, str]]) -> None:
        if self.fail:
            raise OSError("tags cannot be written")
        self.written.append((str(path), comments))
        if self.mark:
            with path.open("ab") as file:
                file.write(TAGS_MARK)
