"""Deterministic in-memory cluster used for the demo, tests and policy simulation.

Each fault has a ground-truth cure, so a remediation policy can be scored
objectively: did the agent pick an action that actually fixes the failure,
and did it undo the ones that did not?
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from curandero.models import Action, Signal
from curandero.runtimes.base import Runtime, RuntimeError_

FAULTS = ("hang", "oom", "bad_deploy", "overload", "dependency_down")


@dataclass
class SimService:
    name: str
    replicas: int = 2
    memory_mb: int = 256
    revision: int = 1
    restarts: int = 0
    faults: dict[str, dict[str, Any]] = field(default_factory=dict)
    base_latency_ms: float = 80.0
    history: list[str] = field(default_factory=list)

    # -- derived state -------------------------------------------------
    def bad_revision(self) -> bool:
        f = self.faults.get("bad_deploy")
        return bool(f) and self.revision >= f.get("revision", self.revision)

    def oom(self) -> bool:
        f = self.faults.get("oom")
        return bool(f) and self.memory_mb < f.get("needs_mb", self.memory_mb * 2)

    def state(self) -> str:
        if self.bad_revision():
            return "crashloop"
        if self.oom():
            return "oomkilled"
        return "running"

    def healthy(self) -> bool:
        return self.state() == "running" and "hang" not in self.faults and "dependency_down" not in self.faults

    def latency(self) -> float:
        f = self.faults.get("overload")
        if not f:
            return self.base_latency_ms
        need = f.get("needs_replicas", self.replicas + 1)
        if self.replicas >= need:
            return self.base_latency_ms
        return self.base_latency_ms * (1 + 15 * (need - self.replicas) / need)

    def error_rate(self) -> float:
        f = self.faults.get("overload")
        if f and self.replicas < f.get("needs_replicas", self.replicas + 1):
            return 0.12
        return 0.0 if self.healthy() else 1.0

    def logs(self) -> list[str]:
        lines: list[str] = []
        if self.bad_revision():
            lines += [f"starting app revision={self.revision}", "process exited with code 1", "Back-off restarting failed container"]
        if self.oom():
            lines += [f"memory usage approaching limit {self.memory_mb}Mi", "Killed process (OOMKilled) exit code 137"]
        if "hang" in self.faults:
            lines += ["worker pool exhausted: 0/8 threads available", "GET /healthz timed out after 5s"]
        if "dependency_down" in self.faults:
            dep = self.faults["dependency_down"].get("dependency", "postgres:5432")
            lines += [f"connect ECONNREFUSED {dep}", f"connection refused: {dep} (retry 5/5)"]
        if self.faults.get("overload") and self.error_rate() > 0:
            lines += ["request queue depth 940 (limit 256)", "503 Service Unavailable: upstream saturated"]
        return lines


class SimRuntime(Runtime):
    name = "sim"
    supported_actions = frozenset({"restart", "scale", "raise_memory_limit", "rollback"})

    def __init__(self, services: list[SimService]):
        self.services = {s.name: s for s in services}
        self.clock = 0.0

    @classmethod
    def demo(cls) -> SimRuntime:
        return cls([SimService("checkout-api"), SimService("payments"), SimService("search")])

    @classmethod
    def from_scenario(cls, scenario: dict[str, Any]) -> SimRuntime:
        services = [
            SimService(
                name=s["name"],
                replicas=s.get("replicas", 2),
                memory_mb=s.get("memory_mb", 256),
                revision=s.get("revision", 1),
            )
            for s in scenario.get("services", [])
        ]
        rt = cls(services)
        for f in scenario.get("faults", []):
            rt.inject(f["service"], f["type"], **{k: v for k, v in f.items() if k not in ("service", "type")})
        return rt

    def inject(self, service: str, fault: str, **params: Any) -> None:
        if fault not in FAULTS:
            raise ValueError(f"unknown fault {fault!r}; choose from {FAULTS}")
        svc = self.services[service]
        if fault == "bad_deploy":
            svc.revision += 1
            params.setdefault("revision", svc.revision)
        svc.faults[fault] = params

    # -- Runtime API ---------------------------------------------------
    def targets(self) -> list[str]:
        return list(self.services)

    def observe(self, target: str) -> list[Signal]:
        s = self.services[target]
        ts = self.clock
        sig = [
            Signal(target, "state", s.state(), ts=ts),
            Signal(target, "restarts", s.restarts, ts=ts),
            Signal(target, "health", s.healthy(), source="probe", ts=ts),
            Signal(target, "latency_p95_ms", round(s.latency(), 1), source="metrics", ts=ts),
            Signal(target, "error_rate", s.error_rate(), source="metrics", ts=ts),
            Signal(target, "cpu_pct", 97.0 if s.faults.get("overload") and s.error_rate() > 0 else 35.0, source="metrics", ts=ts),
            Signal(target, "revision", s.revision, ts=ts),
        ]
        sig += [Signal(target, "log", line, source="logs", ts=ts) for line in s.logs()]
        return sig

    def snapshot(self, target: str) -> dict[str, Any]:
        s = self.services[target]
        return {"replicas": s.replicas, "memory_mb": s.memory_mb, "revision": s.revision}

    def _apply(self, action: Action) -> str:
        s = self.services.get(action.target)
        if s is None:
            raise RuntimeError_(f"no such service {action.target}")
        s.history.append(action.key())
        if action.name == "restart":
            s.restarts += 1
            s.faults.pop("hang", None)  # transient faults clear on restart
            return f"restarted {s.name}"
        if action.name == "scale":
            s.replicas = int(action.params["replicas"])
            return f"scaled {s.name} to {s.replicas} replicas"
        if action.name == "raise_memory_limit":
            s.memory_mb = int(action.params["memory_mb"])
            s.restarts += 1
            return f"set {s.name} memory limit to {s.memory_mb}Mi"
        if action.name == "rollback":
            if s.revision <= 1:
                raise RuntimeError_("no previous revision to roll back to")
            s.revision -= 1
            return f"rolled {s.name} back to revision {s.revision}"
        raise RuntimeError_(f"unhandled action {action.name}")

    def restore(self, target: str, snapshot: dict[str, Any], action: Action) -> str:
        s = self.services[target]
        changed = [f"{k} {getattr(s, k)}->{v}" for k, v in snapshot.items() if getattr(s, k) != v]
        s.replicas, s.memory_mb, s.revision = snapshot["replicas"], snapshot["memory_mb"], snapshot["revision"]
        if not changed:
            return f"{action.name} left no persistent change on {target}; nothing to undo"
        return f"restored {target}: {', '.join(changed)}"

    def wait(self, seconds: float) -> None:
        self.clock += seconds
        for s in self.services.values():
            if s.state() != "running":
                s.restarts += 1

    def now(self) -> float:
        return self.clock
