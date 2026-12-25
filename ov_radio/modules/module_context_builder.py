from pathlib import Path
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from ov_radio.models.account import Account, AccountStatus
from ov_radio.modules.accounts.account_folders import get_account_dir
from ov_radio.modules.accounts.account_scope import AccountScope
from ov_radio.modules.accounts.external_account import ExternalAccount
from ov_radio.modules.call_purpose import CallPurpose
from ov_radio.modules.module import Module
from ov_radio.modules.module_context import ModuleContext
from ov_radio.services.crud.account_service import AccountService
from ov_radio.services.crud.setting_service import SettingService


class ModuleContextBuilder:
    # The only place that reads the settings of a module for a call and the only one that chooses its accounts. By purpose:
    # a download gets the account of the user of the work, else the server's, else none; a personal call (suggest, find)
    # only the user's own, never the server's; meta none. An expired account counts as not there; a blocked one does not,
    # so a work never jumps to the account of the server while its own is blocked

    def __init__(self, session: AsyncSession) -> None:
        self.session = session
        self.account_service = AccountService(session)

    async def build_context(self, module: Module, purpose: CallPurpose, user_id: int | None,
                            cache_dir: Path | None) -> ModuleContext:
        # cache_dir only for a download, the folder its flow made
        settings = await SettingService(self.session).get_values_by_prefix(module.name + ".")
        accounts = {}
        for account_class in module.ACCOUNTS:
            accounts[account_class.NAME] = await self.choose_account(account_class, purpose, user_id)
        return ModuleContext(self.session, settings, accounts, cache_dir)

    async def choose_account(self, account_class: type[ExternalAccount], purpose: CallPurpose,
                             user_id: int | None) -> ExternalAccount | None:
        if purpose == CallPurpose.META:
            return None
        if user_id is not None and AccountScope.USER in account_class.SCOPES:
            account = await self.find_usable_account(account_class.NAME, user_id)
            if account is not None:
                return self.build_account(account_class, account)
        if purpose == CallPurpose.DOWNLOAD and AccountScope.SERVER in account_class.SCOPES:
            account = await self.find_usable_account(account_class.NAME, None)
            if account is not None:
                return self.build_account(account_class, account)
        return None

    async def find_usable_account(self, name: str, user_id: int | None) -> Account | None:
        account = await self.account_service.find_account(user_id, name)
        if account is None or account.status == AccountStatus.EXPIRED:
            return None
        return account

    def build_account(self, account_class: type[ExternalAccount], account: Account) -> ExternalAccount:
        values: dict[str, Any] = self.account_service.read_values(account)
        return account_class(account.id, values, get_account_dir(account.id))
