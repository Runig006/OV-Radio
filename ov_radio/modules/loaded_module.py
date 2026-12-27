from ov_radio.modules.module import Module

# The kinds of module a manifest names in its type, shown by the front; one that names none is of the last
MODULE_TYPES = ("source", "meta", "discover", "api", "output", "other")
DEFAULT_MODULE_TYPE = "other"


class LoadedModule:
    def __init__(self, name: str, version: str, priority: int, state: str, error: str | None,
                 instance: Module | None, module_type: str = DEFAULT_MODULE_TYPE) -> None:
        self.name = name
        self.version = version
        self.priority = priority
        self.module_type = module_type
        self.state = state
        self.error = error
        self.instance = instance

        # The switch of the core, read at start; a module switched off is not started
        self.is_enabled = True
        self.is_running = False
