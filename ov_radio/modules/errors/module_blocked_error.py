class ModuleBlockedError(Exception):
    # The outside service of a module refuses everything the module asks, for now: it is not a failure of the work, which
    # waits until the block ends. The flow that called the module sets its name and the id of the account of the call (None
    # without account)

    def __init__(self, message: str, module_name: str = "", account_id: int | None = None) -> None:
        super().__init__(message)
        self.module_name = module_name
        self.account_id = account_id
