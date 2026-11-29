"""Diagnosis: incident -> ranked hypotheses, each bound to one catalog action."""

from __future__ import annotations

from typing import Any, Protocol

from curandero.models import Attempt, Diagnosis, Incident


class Diagnoser(Protocol):
    def diagnose(self, incident: Incident, facts: dict[str, Any], failed: list[Attempt]) -> Diagnosis: ...


def build_diagnoser(cfg) -> Diagnoser:
    from curandero.diagnosis.rules import RuleDiagnoser

    rules = RuleDiagnoser(cfg.policy)
    if cfg.llm.provider == "none":
        return rules
    from curandero.diagnosis.llm import LLMDiagnoser, make_provider

    return LLMDiagnoser(make_provider(cfg.llm), fallback=rules, policy=cfg.policy, redact=cfg.llm.redact)
