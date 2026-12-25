from dataclasses import dataclass
from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.modules.accounts.external_account import ExternalAccount


@dataclass
class ModuleContext:
    # What a module gets in every call it answers: the session, its settings and its accounts, by the NAME of each account
    # of the module, None when the call has none of that type. Built only by ModuleContextBuilder
    session: AsyncSession
    settings: dict[str, Any]
    accounts: dict[str, ExternalAccount | None]

    # The folder of the flow for the files a download stages; None in a call that downloads nothing
    cache_dir: Path | None

    def get_cache_dir(self) -> Path:
        if self.cache_dir is None:
            raise RuntimeError("Only a download call has a cache dir")
        return self.cache_dir
