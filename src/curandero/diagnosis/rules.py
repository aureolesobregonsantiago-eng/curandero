"""Deterministic, explainable diagnosis. Works with no network and no API key.

Principle: when evidence is ambiguous, prefer the cheapest reversible action
first and let verification decide. When evidence is specific, act on it.
"""

from __future__ import annotations

import re
from typing import Any

from curandero.config import PolicyConfig
from curandero.models import Action, Attempt, Diagnosis, Hypothesis, Incident

DEPENDENCY = re.compile(r"ECONNREFUSED|connection refused|could not connect|no route to host|name resolution", re.I)
DETERMINISTIC_CRASH = re.compile(r"Traceback|panic:|ImportError|ModuleNotFoundError|segmentation fault|undefined symbol", re.I)
SATURATION = re.compile(r"queue depth|503|saturated|too many requests|thread pool|worker pool exhausted", re.I)


class RuleDiagnoser:
    name = "rules"

    def __init__(self, policy: PolicyConfig):
        self.policy = policy

    def diagnose(self, incident: Incident, facts: dict[str, Any], failed: list[Attempt]) -> Diagnosis:
        t = incident.target
        logs = "\n".join(incident.logs())
        revision = int(facts.get("revision") or _signal(incident, "revision") or 1)
        hyps: list[Hypothesis] = []

        if incident.kind == "oom":
            current = int(facts.get("memory_mb") or 256)
            target_mb = min(self.policy.max_memory_mb, max(current * 2, 256))
            hyps.append(
                Hypothesis(
                    "memory limit below working set",
                    0.85,
                    Action("raise_memory_limit", t, {"memory_mb": target_mb}),
                    f"OOMKilled at {current}Mi; doubling to {target_mb}Mi (cap {self.policy.max_memory_mb}Mi)",
                )
            )
            hyps.append(Hypothesis("transient memory spike", 0.2, Action("restart", t), "restart clears leaked heap"))

        elif incident.kind == "bad_image":
            hyps.append(
                Hypothesis(
                    "new revision references a missing image", 0.9, Action("rollback", t), "image pull failing on the latest revision"
                )
            )

        elif incident.kind == "crash_loop":
            if DETERMINISTIC_CRASH.search(logs) and revision > 1:
                hyps.append(
                    Hypothesis(
                        "regression in latest revision", 0.8, Action("rollback", t), f"deterministic crash signature on revision {revision}"
                    )
                )
                hyps.append(Hypothesis("corrupted local state", 0.2, Action("restart", t), "fresh start"))
            else:
                hyps.append(
                    Hypothesis(
                        "transient crash", 0.55, Action("restart", t), "exit cause ambiguous; a restart is the cheapest reversible probe"
                    )
                )
                if revision > 1:
                    hyps.append(
                        Hypothesis(
                            "regression in latest revision",
                            0.45,
                            Action("rollback", t),
                            f"revision {revision} is recent; previous revision is a known-good candidate",
                        )
                    )

        elif incident.kind == "unhealthy":
            if DEPENDENCY.search(logs):
                hyps.append(
                    Hypothesis(
                        "upstream dependency unavailable",
                        0.85,
                        Action("escalate", t),
                        "logs show the dependency refusing connections; restarting this service cannot fix it",
                    )
                )
                hyps.append(Hypothesis("stale connection pool", 0.15, Action("restart", t), "reconnect on start"))
            else:
                hyps.append(
                    Hypothesis(
                        "process wedged (deadlock or exhausted pool)", 0.7, Action("restart", t), "running but failing health checks"
                    )
                )

        elif incident.kind == "slo_breach":
            replicas = int(facts.get("replicas") or _signal(incident, "replicas") or 1)
            target_n = min(self.policy.max_replicas, max(replicas + 1, replicas * 2))
            cpu = _signal(incident, "cpu_pct") or 0
            conf = 0.8 if (cpu and cpu > 80) or SATURATION.search(logs) else 0.45
            if target_n > replicas:
                hyps.append(
                    Hypothesis(
                        "capacity saturation",
                        conf,
                        Action("scale", t, {"replicas": target_n}),
                        f"latency/error SLO breached at cpu={cpu}%; scaling {replicas}->{target_n}",
                    )
                )
            hyps.append(Hypothesis("degraded instance", 0.3, Action("restart", t), "recycle slow instances"))

        hyps.sort(key=lambda h: h.confidence, reverse=True)
        return Diagnosis(incident.id, hyps, engine=self.name)


def _signal(incident: Incident, kind: str):
    vals = [s.value for s in incident.evidence if s.kind == kind]
    return vals[-1] if vals else None
