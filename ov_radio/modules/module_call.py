from dataclasses import dataclass
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.modules.accounts.external_account import ExternalAccount


@dataclass
class ModuleCall:
    # What a module gets in every call it answers: the session, its settings and its accounts, by the NAME of each account
    # of the module, None when the call has none of that type. Built only by ModuleCallBuilder
    session: AsyncSession
    settings: dict[str, Any]
    accounts: dict[str, ExternalAccount | None]
