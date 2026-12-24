import shutil
from pathlib import Path

from ov_radio.config import get_settings


def get_accounts_dir() -> Path:
    # The folders of the accounts, each of one account alone: work_dir/accounts/<id>
    return Path(get_settings().work_dir) / "accounts"


def get_account_dir(account_id: int) -> Path:
    return get_accounts_dir() / str(account_id)


def remove_account_dir(account_id: int) -> None:
    shutil.rmtree(get_account_dir(account_id), ignore_errors=True)


def remove_orphan_account_dirs(account_ids: list[int]) -> None:
    # The folders that have no account row: the account was deleted, or its user with it
    accounts_dir = get_accounts_dir()
    if not accounts_dir.is_dir():
        return
    known_names = set()
    for account_id in account_ids:
        known_names.add(str(account_id))
    for folder in accounts_dir.iterdir():
        if folder.name not in known_names:
            shutil.rmtree(folder, ignore_errors=True)
