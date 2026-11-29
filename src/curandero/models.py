"""Core domain types. Plain dataclasses, no I/O, no third-party deps."""

from __future__ import annotations

import time
import uuid
from dataclasses import asdict, dataclass, field
from enum import StrEnum
from typing import Any


class Outcome(StrEnum):
    HEALED = "healed"  # an action was applied and verification passed
    ESCALATED = "escalated"  # the agent decided a human must act
    SUGGESTED = "suggested"  # suggest mode: plan produced, nothing applied
    BLOCKED = "blocked"  # every candidate action was refused by policy
    FAILED = "failed"  # attempts exhausted, every change rolled back


@dataclass(frozen=True)
class Signal:
    """One observation about one target (container, deployment, service)."""

    target: str
    kind: str  # state | restarts | health | memory_pct | cpu_pct | latency_p95_ms | error_rate | log
    value: Any
    source: str = "runtime"
    ts: float = field(default_factory=time.time)


@dataclass
class Incident:
    target: str
    kind: str  # crash_loop | oom | unhealthy | slo_breach
    evidence: list[Signal]
    severity: str = "high"
    id: str = field(default_factory=lambda: "inc-" + uuid.uuid4().hex[:8])
    opened_at: float = field(default_factory=time.time)

    def evidence_of(self, kind: str) -> list[Signal]:
        return [s for s in self.evidence if s.kind == kind]

    def logs(self) -> list[str]:
        return [str(s.value) for s in self.evidence if s.kind == "log"]


@dataclass(frozen=True)
class Action:
    name: str  # restart | scale | raise_memory_limit | rollback | escalate
    target: str
    params: dict[str, Any] = field(default_factory=dict)

    def key(self) -> str:
        args = ",".join(f"{k}={v}" for k, v in sorted(self.params.items()))
        return f"{self.name}({args})"


# Risk is a property of the action type, not of the model's opinion.
ACTION_RISK: dict[str, int] = {
    "escalate": 0,
    "restart": 1,
    "scale": 2,
    "raise_memory_limit": 2,
    "rollback": 3,
}
ACTION_CATALOG = tuple(ACTION_RISK)


@dataclass
class Hypothesis:
    cause: str
    confidence: float
    action: Action
    rationale: str = ""


@dataclass
class Diagnosis:
    incident_id: str
    hypotheses: list[Hypothesis]
    engine: str  # "rules" | "llm:<provider>" | "llm:<provider>+rules-fallback"


@dataclass
class Attempt:
    hypothesis: Hypothesis
    decision: str  # allowed | blocked:<reason> | suggest-only
    applied: bool = False
    verified: bool | None = None
    rolled_back: bool = False
    detail: str = ""
    duration_s: float = 0.0


@dataclass
class Receipt:
    """Tamper-evident record of one incident, from detection to verdict."""

    incident: Incident
    diagnosis_engine: str
    attempts: list[Attempt]
    outcome: Outcome
    started_at: float
    finished_at: float
    prev_hash: str = ""
    hash: str = ""

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        d["outcome"] = self.outcome.value
        return d
