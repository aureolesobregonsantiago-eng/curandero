"""Verification: a fix only counts if the target stays healthy for N consecutive checks."""

from __future__ import annotations

from dataclasses import dataclass

from curandero.config import VerifyConfig
from curandero.detect import Detector


@dataclass
class Verdict:
    ok: bool
    detail: str


def verify(observe, runtime, detector: Detector, target: str, cfg: VerifyConfig) -> Verdict:
    start = runtime.now()
    streak, checks = 0, 0
    last: list[str] = []
    while runtime.now() - start < cfg.timeout_seconds:
        runtime.wait(cfg.interval_seconds)
        checks += 1
        last = detector.findings(target, observe(target))
        streak = 0 if last else streak + 1
        if streak >= cfg.checks:
            return Verdict(True, f"healthy for {streak} consecutive checks")
    return Verdict(False, f"still failing after {checks} checks: {', '.join(last) or 'unstable'}")
