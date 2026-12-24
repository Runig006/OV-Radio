from datetime import datetime


class ModuleBlock:
    # What the outside service of a module refuses for now to one of its accounts (account_id None: a call without
    # account), kept by ModuleBlocks: the text of the last refusal, until when the account is not used, how many refusals
    # in a row, the work that tests the service when the time has passed, and the works that wait for the block to end

    def __init__(self, module_name: str, account_id: int | None, blocked_until: datetime) -> None:
        self.module_name = module_name
        self.account_id = account_id
        self.error = ""
        self.blocked_until = blocked_until
        self.count = 0
        self.probe_work_id: int | None = None
        self.waiting_work_ids: set[int] = set()

        # The waiting works have to be given their new run_at: the block changed meanwhile
        self.is_release_pending = False
