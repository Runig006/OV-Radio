import asyncio
import logging
from datetime import timedelta
from functools import lru_cache

from ov_radio.database.sessions import session_factory
from ov_radio.database.base import utc_now
from ov_radio.modules.accounts.account_folders import get_account_dir, remove_orphan_account_dirs
from ov_radio.modules.errors.account_expired_error import AccountExpiredError
from ov_radio.modules.module_registry import get_module_registry
from ov_radio.services.crud.account_service import AccountService

logger = logging.getLogger(__name__)

# What a renew that failed for another reason than a dead session waits before it is tried again
RETRY_HOURS = 1

# How long the loop waits to look again after it could not look at all: the database down
LOOP_RETRY_SECONDS = 30


class AccountWorker:
    # Keeps the sessions of the external accounts alive: it sleeps until the next renew_at or a wake-up and renews each due
    # account of a running module. A dead session (AccountExpiredError) leaves the account EXPIRED, any other error is a
    # temporary failure that is tried again in an hour. No transaction stays open while the service answers, an account is
    # never renewed twice at once, and a renew that ends after the account was connected again, or deleted, saves nothing
    # over it. The folders of the accounts that have no row go away, so a deleted user leaves nothing on disk

    def __init__(self) -> None:
        self.event = asyncio.Event()
        self.renewing_ids: set[int] = set()

    def wake_worker(self) -> None:
        self.event.set()

    async def run(self) -> None:
        while True:
            # Cleared before looking, so a wake-up meanwhile is not lost
            self.event.clear()
            seconds = await self.renew_due_accounts_or_retry()
            try:
                await asyncio.wait_for(self.event.wait(), timeout=seconds)
            except TimeoutError:
                pass

    async def renew_due_accounts_or_retry(self) -> float | None:
        # A failure while looking does not end the loop: it is logged and the loop looks again in a while
        try:
            return await self.renew_due_accounts()
        except Exception:
            logger.exception(f"The account worker could not renew the accounts, trying again in {LOOP_RETRY_SECONDS} s")
            return LOOP_RETRY_SECONDS

    async def renew_due_accounts(self) -> float | None:
        # Renews the due accounts; answers the seconds to the next renew, None when none is waiting
        names = get_module_registry().list_running_account_names()
        async with session_factory() as session:
            service = AccountService(session)
            account_ids = await service.find_all_account_ids()
            due_accounts = await service.find_due_accounts(names, utc_now())
            due_ids = []
            for account in due_accounts:
                due_ids.append(account.id)
        await asyncio.to_thread(remove_orphan_account_dirs, account_ids)
        for account_id in due_ids:
            await self.renew_account(account_id)

        async with session_factory() as session:
            next_renew_at = await AccountService(session).find_next_renew_at(names)
        if next_renew_at is None:
            return None
        return max((next_renew_at - utc_now()).total_seconds(), 0)

    async def renew_account(self, account_id: int) -> bool:
        # False when this account is being renewed already: it is never renewed twice at once
        if account_id in self.renewing_ids:
            return False
        self.renewing_ids.add(account_id)
        try:
            await self.run_renew(account_id)
        finally:
            self.renewing_ids.discard(account_id)
        return True

    async def run_renew(self, account_id: int) -> None:
        # The account is read and its session closed before the service is asked
        registry = get_module_registry()
        async with session_factory() as session:
            service = AccountService(session)
            rows = await service.find_by_ids([account_id])
            if not rows:
                return
            read_encrypted = rows[0].values_encrypted
            values = service.read_values(rows[0])
            _, account_class = registry.find_account_type(rows[0].name)
        account = account_class(account_id, values, get_account_dir(account_id))
        try:
            await account.renew()
        except AccountExpiredError as error:
            logger.warning(f"The account {account_class.NAME} {account_id} expired: {error}")
            await self.save_expired(account_id, read_encrypted, str(error))
            return
        except Exception as error:
            error_text = str(error)
            if not error_text:
                error_text = type(error).__name__
            logger.warning(f"The account {account_class.NAME} {account_id} could not be renewed: {error_text}")
            await self.save_failure(account_id, read_encrypted, error_text)
            return
        async with session_factory() as session:
            await AccountService(session).save_renewed(account_id, read_encrypted, account.values, account.get_renew_at())

    async def save_expired(self, account_id: int, read_encrypted: str, error_text: str) -> None:
        async with session_factory() as session:
            await AccountService(session).save_expired(account_id, read_encrypted, error_text)

    async def save_failure(self, account_id: int, read_encrypted: str, error_text: str) -> None:
        async with session_factory() as session:
            retry_at = utc_now() + timedelta(hours=RETRY_HOURS)
            await AccountService(session).save_renew_failure(account_id, read_encrypted, error_text, retry_at)


@lru_cache
def get_account_worker() -> AccountWorker:
    return AccountWorker()
