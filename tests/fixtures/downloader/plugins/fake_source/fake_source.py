from typing import TYPE_CHECKING

from ov_radio.modules.base.context import ModuleContext
from ov_radio.modules.base.module import Module

from .fake_downloader import FakeDownloader

if TYPE_CHECKING:
    from ov_radio.modules.base.registry import ModuleRegistry


class FakeSource(Module):
    # Module with one downloader of the type "fake"; the test reaches it as module.downloader
    def __init__(self, context: ModuleContext) -> None:
        super().__init__(context)
        self.downloader = FakeDownloader(context)

    def register(self, registry: "ModuleRegistry") -> None:
        registry.add_downloader(self, self.downloader)
