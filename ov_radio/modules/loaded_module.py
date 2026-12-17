from ov_radio.modules.module import Module


class LoadedModule:
    def __init__(self, name: str, version: str, priority: int, state: str, error: str | None,
                 instance: Module | None) -> None:
        self.name = name
        self.version = version
        self.priority = priority
        self.state = state
        self.error = error
        self.instance = instance

        # The switch of the core, read at start; a module switched off is not started
        self.is_enabled = True
        self.is_running = False
