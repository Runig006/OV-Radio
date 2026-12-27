from datetime import datetime
from pathlib import Path
from typing import Any

from ov_radio.modules.accounts.account_scope import AccountScope


class ExternalAccount:
    # An account of an outside service a module can use, a whole class of its own: the core keeps its values encrypted,
    # draws its screen, chooses which one a call uses and renews it; only the class knows what the values mean. One per
    # type and user, plus one of the server
    NAME: str
    SCOPES: tuple[AccountScope, ...]

    # account_id is None until the account is saved; values are JSON values, what the core encrypts; work_dir is a
    # folder of this account alone, None until it is saved
    def __init__(self, account_id: int | None, values: dict[str, Any], work_dir: Path | None) -> None:
        self.account_id = account_id
        self.values = values
        self.work_dir = work_dir

    # What the screen asks for, the same shape as the fields of a form of Module.list_resources_forms: [{key, type,
    # default, required, choices, minimum, maximum}], with the type secret too (its value is never shown again) and
    # multiline for a text of many lines. Their texts are in the locales of the module at accounts.<name>.fields.<key>
    @classmethod
    def list_fields(cls) -> list[dict[str, Any]]:
        raise NotImplementedError

    # Checks the values with the service and leaves what it keeps in self.values. It raises AccountRejectedError, with a
    # text that holds no secret, when the service does not take them
    async def connect(self, values: dict[str, Any]) -> None:
        raise NotImplementedError

    # Keeps the session alive and updates self.values. It raises AccountExpiredError when the session is dead; any other
    # exception is a temporary failure and it is tried again later
    async def renew(self) -> None:
        raise NotImplementedError

    # When the next renew is due; None means never
    def get_renew_at(self) -> datetime | None:
        raise NotImplementedError
