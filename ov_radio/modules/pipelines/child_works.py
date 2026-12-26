from dataclasses import dataclass
from typing import Any


@dataclass
class ChildWorks:
    # What a parent hands its worker when it has to wait: its payload with the step it goes on with, and the works it
    # waits for, each {key, type, payload}. The worker saves them all in one transaction, so a step cut short leaves
    # nothing, and wakes the parent when the last child ends
    payload: dict[str, Any]
    works: list[dict[str, Any]]
