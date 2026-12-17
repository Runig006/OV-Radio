from typing import Any

from ov_radio.models.song import Song


# The comments of the other modules stay; the one of module_name is set, or taken out when comment is None
def build_module_comments(song: Song, module_name: str, comment: str | None) -> dict[str, Any] | None:
    comments: dict[str, Any] = {}
    if song.module_comments is not None:
        comments.update(song.module_comments)
    if comment is None:
        comments.pop(module_name, None)
    else:
        comments[module_name] = comment
    if not comments:
        return None
    return comments
