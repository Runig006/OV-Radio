import abc
from typing import Any, ClassVar

from ov_radio.modules.base.setting_definition import SettingDefinition
from ov_radio.modules.downloaders.search_result import SearchResult


class Downloader(abc.ABC):
    # What a module registers to bring songs from one kind of source (e.g. "youtube"). A type is never guessed
    # from a URL or an id: the user chooses it and the system dispatches by it.
    TYPE: ClassVar[str]

    # Options of a source of this type, same definitions as module settings; they live in the "options" of the
    # source entry and arrive in sync() inside source. Translations: modules.<module>.sources.<type>.<key>
    OPTIONS: ClassVar[list[SettingDefinition]] = []

    def parse(self, text: str) -> dict[str, Any] | None:
        # Turns what a user pastes (a URL or an id) into a ref of this type; None when it is not one
        return None

    @abc.abstractmethod
    async def sync(self, source: dict[str, Any], playlist_id: int | None, settings: dict[str, Any]) -> None:
        # Brings what the source holds into the system; the module decides how (remote calls, binaries, its own
        # database session, any project service). source is the whole source entry. Raises ModuleError subclasses;
        # a container that does not exist MUST raise NotFoundError, never return as if it were empty.
        ...

    async def search(self, query: str, limit: int, settings: dict[str, Any]) -> list[SearchResult] | None:
        # None means this downloader cannot search; an empty list means it searched and found nothing
        return None
