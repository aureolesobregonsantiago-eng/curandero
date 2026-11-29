"""Turn raw signals into incidents. Pure functions + a little memory for deltas."""

from __future__ import annotations

from curandero.config import SLOConfig
from curandero.models import Incident, Signal

# Highest priority first: if a container is OOM-killed, that is the incident,
# even though it is also unhealthy and breaching its SLO.
PRIORITY = ("oom", "crash_loop", "bad_image", "unhealthy", "slo_breach")


def _last(signals: list[Signal], kind: str):
    vals = [s.value for s in signals if s.kind == kind]
    return vals[-1] if vals else None


class Detector:
    def __init__(self, slo: SLOConfig):
        self.slo = slo
        self._restarts: dict[str, int] = {}

    def findings(self, target: str, signals: list[Signal]) -> list[str]:
        found: list[str] = []
        state = _last(signals, "state")
        if state == "oomkilled" or _last(signals, "exit_code") == 137:
            found.append("oom")
        if state in ("crashloop", "exited"):
            found.append("crash_loop")
        if state == "image_pull_error":
            found.append("bad_image")
        restarts = _last(signals, "restarts")
        if restarts is not None:
            prev = self._restarts.get(target, restarts)
            self._restarts[target] = restarts
            if restarts - prev >= self.slo.restarts and "crash_loop" not in found:
                found.append("crash_loop")
        health = _last(signals, "health")
        if health is False or state == "degraded":
            found.append("unhealthy")
        lat = _last(signals, "latency_p95_ms")
        err = _last(signals, "error_rate")
        mem = _last(signals, "memory_pct")
        if (
            (lat is not None and lat > self.slo.latency_p95_ms)
            or (err is not None and err > self.slo.error_rate and health is not False)
            or (mem is not None and mem > self.slo.memory_pct)
        ):
            found.append("slo_breach")
        return found

    def detect(self, target: str, signals: list[Signal]) -> Incident | None:
        found = self.findings(target, signals)
        if not found:
            return None
        kind = min(found, key=PRIORITY.index)
        severity = "critical" if kind in ("oom", "crash_loop", "bad_image") else "high"
        return Incident(target=target, kind=kind, evidence=list(signals), severity=severity)

    def is_healthy(self, target: str, signals: list[Signal]) -> bool:
        return not self.findings(target, signals)
