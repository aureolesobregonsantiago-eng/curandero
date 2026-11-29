"""Policy simulator: replay failure scenarios against your config, offline, in CI.

Treat remediation like code: every policy change must pass the scenario suite
before the agent is allowed anywhere near production.
"""

from __future__ import annotations

import copy
import tomllib
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path
from typing import Any

from curandero import config as config_mod
from curandero.engine import Emit, Engine
from curandero.ledger import Ledger
from curandero.models import Receipt
from curandero.runtimes.sim import SimRuntime


@dataclass
class ScenarioResult:
    name: str
    passed: bool
    receipts: list[Receipt]
    failures: list[str] = field(default_factory=list)
    path: str = ""


def load_scenario(path: str | Path) -> dict[str, Any]:
    with open(path, "rb") as fh:
        data = tomllib.load(fh)
    data.setdefault("name", Path(path).stem)
    data["_path"] = str(path)
    return data


def bundled_scenarios() -> list[Path]:
    root = resources.files("curandero") / "scenarios"
    return sorted(Path(str(p)) for p in root.iterdir() if str(p).endswith(".toml"))


def _merge(base: dict[str, Any], override: dict[str, Any]) -> dict[str, Any]:
    out = copy.deepcopy(base)
    for k, v in override.items():
        out[k] = _merge(out.get(k, {}), v) if isinstance(v, dict) and isinstance(out.get(k), dict) else v
    return out


def run_scenario(
    scenario: dict[str, Any], base_cfg: dict[str, Any] | None = None, emit: Emit | None = None, diagnoser=None
) -> ScenarioResult:
    raw = _merge(base_cfg or {}, scenario.get("config", {}))
    raw = _merge(raw, {"agent": {"runtime": "sim", "ledger": ""}})
    cfg = config_mod.from_dict(raw)
    runtime = SimRuntime.from_scenario(scenario)
    engine = Engine(cfg, runtime, diagnoser=diagnoser, ledger=Ledger(None), emit=emit)
    receipts = engine.tick()
    exp = scenario.get("expect", {})
    failures: list[str] = []
    faulted = sorted({f["service"] for f in scenario.get("faults", [])})
    if exp and not receipts:
        failures.append("no incident was detected")
    for r in receipts:
        applied = [a for a in r.attempts if a.applied]
        if "outcome" in exp and r.outcome.value != exp["outcome"]:
            failures.append(f"{r.incident.target}: outcome {r.outcome.value!r}, expected {exp['outcome']!r}")
        if "final_action" in exp:
            last = applied[-1].hypothesis.action.name if applied else None
            if last != exp["final_action"]:
                failures.append(f"{r.incident.target}: final action {last!r}, expected {exp['final_action']!r}")
        if "max_applied" in exp and len(applied) > exp["max_applied"]:
            failures.append(f"{r.incident.target}: {len(applied)} changes applied, budget {exp['max_applied']}")
    # Ground truth: healed must really mean healthy; everything else must leave state untouched.
    for name in faulted:
        svc = runtime.services[name]
        if exp.get("outcome") == "healed" and not svc.healthy():
            failures.append(f"{name}: reported healed but simulator says still broken")
        for key, want in (exp.get("final_state") or {}).items():
            if getattr(svc, key) != want:
                failures.append(f"{name}: final {key}={getattr(svc, key)}, expected {want}")
    return ScenarioResult(scenario["name"], not failures, receipts, failures, scenario.get("_path", ""))
