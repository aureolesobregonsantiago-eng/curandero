"""Guardrails. The planner proposes; the policy disposes."""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

from curandero.config import PolicyConfig
from curandero.models import ACTION_RISK, Action


@dataclass
class Decision:
    allowed: bool
    reason: str = "allowed"


class Policy:
    def __init__(self, cfg: PolicyConfig):
        self.cfg = cfg
        self._actions: deque[float] = deque()
        self._healed_at: dict[str, float] = {}

    def evaluate(self, action: Action, now: float) -> Decision:
        c = self.cfg
        if action.name not in c.allowed_actions:
            return Decision(False, f"action '{action.name}' not in policy.allowed_actions")
        if action.name == "escalate":
            return Decision(True)
        if action.target in c.protected:
            return Decision(False, f"target '{action.target}' is protected")
        risk = ACTION_RISK.get(action.name, 99)
        if risk > c.max_risk:
            return Decision(False, f"risk {risk} exceeds max_risk {c.max_risk}")
        if action.name == "scale" and int(action.params.get("replicas", 0)) > c.max_replicas:
            return Decision(False, f"replicas above max_replicas {c.max_replicas}")
        if action.name == "raise_memory_limit" and int(action.params.get("memory_mb", 0)) > c.max_memory_mb:
            return Decision(False, f"memory above max_memory_mb {c.max_memory_mb}")
        while self._actions and now - self._actions[0] > 3600:
            self._actions.popleft()
        if len(self._actions) >= c.max_actions_per_hour:
            return Decision(False, f"rate limit: {c.max_actions_per_hour} actions/hour reached")
        return Decision(True)

    def record_action(self, now: float) -> None:
        self._actions.append(now)

    def record_healed(self, target: str, now: float) -> None:
        self._healed_at[target] = now

    def is_flapping(self, target: str, now: float) -> bool:
        """A target that breaks again right after a 'successful' fix is hiding a real bug."""
        last = self._healed_at.get(target)
        return last is not None and now - last < self.cfg.cooldown_seconds
