from __future__ import annotations

import time
from abc import ABC, abstractmethod
from typing import Any

from curandero.models import Action, Signal


class UnsupportedAction(Exception):
    """The runtime cannot perform this action; the planner tries the next hypothesis."""


class RuntimeError_(Exception):
    """An action was attempted but the runtime reported a failure."""


class Runtime(ABC):
    name = "abstract"
    supported_actions: frozenset[str] = frozenset()

    @abstractmethod
    def targets(self) -> list[str]: ...

    @abstractmethod
    def observe(self, target: str) -> list[Signal]: ...

    @abstractmethod
    def snapshot(self, target: str) -> dict[str, Any]:
        """Capture everything needed to undo any supported action on target."""

    @abstractmethod
    def _apply(self, action: Action) -> str: ...

    @abstractmethod
    def restore(self, target: str, snapshot: dict[str, Any], action: Action) -> str: ...

    def supports(self, action_name: str) -> bool:
        return action_name == "escalate" or action_name in self.supported_actions

    def apply(self, action: Action) -> str:
        if not self.supports(action.name):
            raise UnsupportedAction(f"{self.name} runtime cannot '{action.name}'")
        if action.name == "escalate":
            return "escalated to a human; no change made"
        return self._apply(action)

    # Clock: real runtimes sleep, the simulator advances virtual time instantly.
    def wait(self, seconds: float) -> None:
        time.sleep(seconds)

    def now(self) -> float:
        return time.time()
