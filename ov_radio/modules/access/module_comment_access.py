from typing import Any

from ov_radio.models.song import Song


class ModuleCommentAccess:
    # The module_comments of a song as one module writes them: only its own entry, the others stay. The module gets it
    # already bound to its name (Module.module_comments)

    def __init__(self, module_name: str) -> None:
        self.module_name = module_name

    def build_module_comments(self, song: Song, comment: str | None) -> dict[str, Any] | None:
        # The comments of the other modules stay; the one of this module is set, or taken out when comment is None
        comments: dict[str, Any] = {}
        if song.module_comments is not None:
            comments.update(song.module_comments)
        if comment is None:
            comments.pop(self.module_name, None)
        else:
            comments[self.module_name] = comment
        if not comments:
            return None
        return comments
