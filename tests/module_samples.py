from pathlib import Path

# Plugin sources shared by the module tests; {name} and {extra} are filled in by the test

DOWNLOADER_MANIFEST = """
name = "{name}"
version = "1.0.0"
entry = "main:Plugin"
{extra}

[[settings]]
key = "timeout_seconds"
type = "int"
default = 60
minimum = 10
"""

METADATA_MANIFEST = """
name = "{name}"
version = "2.0.0"
entry = "main:Plugin"
"""

DOWNLOADER_CODE = """
from typing import Any

from ov_radio.modules.base.module import Module
from ov_radio.modules.base.module_health import ModuleHealth
from ov_radio.modules.downloaders.downloader import Downloader


class DemoDownloader(Downloader):
    TYPE = "demo"

    async def sync(self, source: dict[str, Any], playlist_id: int | None, settings: dict[str, Any]) -> None:
        return None


class Plugin(Module):
    def __init__(self, context) -> None:
        super().__init__(context)
        self.downloader = DemoDownloader()

    def register(self, registry) -> None:
        registry.add_downloader(self, self.downloader)

    async def health(self, settings: dict[str, Any]) -> ModuleHealth:
        return ModuleHealth(ok=True, message=str(settings.get("timeout_seconds")), version="1.2")
"""

METADATA_CODE = """
from typing import Any

from ov_radio.modules.base.module import Module
from ov_radio.modules.base.module_health import ModuleHealth
from ov_radio.modules.metadata.metadata_provider import MetadataProvider


class DemoProvider(MetadataProvider):
    PROVIDERS = ["demo"]

    async def search(self, info, file, settings: dict[str, Any]):
        return []

    async def lookup(self, external_ids, settings: dict[str, Any]):
        return None


class Plugin(Module):
    def __init__(self, context) -> None:
        super().__init__(context)
        self.provider = DemoProvider()

    def register(self, registry) -> None:
        registry.add_metadata_provider(self, self.provider)

    async def health(self, settings: dict[str, Any]) -> ModuleHealth:
        return ModuleHealth(ok=True, message=None, version=None)
"""


# Not a module: it derives from Module no more than from anything else
PLAIN_CODE = """
class Plugin:
    def __init__(self, context) -> None:
        self.context = context
"""

# A downloader module whose register fails after it registered
FAILING_REGISTER_CODE = DOWNLOADER_CODE + """
    def register(self, registry) -> None:
        registry.add_downloader(self, self.downloader)
        raise RuntimeError("register failed")
"""


def make_plugin(plugins_dir: Path, name: str, manifest: str, code: str, files: dict[str, str] | None = None) -> Path:
    # A plugin folder with its manifest and entry file; extra files are given by relative path
    directory = plugins_dir / name
    directory.mkdir()
    (directory / "manifest.toml").write_text(manifest, encoding="utf-8")
    (directory / "main.py").write_text(code, encoding="utf-8")
    if files is not None:
        for relative_path, content in files.items():
            file_path = directory / relative_path
            file_path.parent.mkdir(parents=True, exist_ok=True)
            file_path.write_text(content, encoding="utf-8")
    return directory
