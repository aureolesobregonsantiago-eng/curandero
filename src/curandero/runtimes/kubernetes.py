"""Kubernetes runtime: drives kubectl, so it inherits your kubeconfig and RBAC.

Opt-in per Deployment via a label selector (default curandero.io/enabled=true).
"""

from __future__ import annotations

import json
from typing import Any

from curandero.config import KubernetesConfig
from curandero.models import Action, Signal
from curandero.runtimes.base import Runtime, RuntimeError_
from curandero.runtimes.docker import Runner, subprocess_runner


class KubernetesRuntime(Runtime):
    name = "kubernetes"
    supported_actions = frozenset({"restart", "scale", "raise_memory_limit", "rollback"})

    def __init__(self, cfg: KubernetesConfig, run: Runner = subprocess_runner):
        self.cfg = cfg
        self.run = run

    def _kubectl(self, *args: str) -> str:
        base = ["kubectl", "-n", self.cfg.namespace]
        if self.cfg.context:
            base += ["--context", self.cfg.context]
        return self.run(base + list(args))

    def _deployment(self, target: str) -> dict[str, Any]:
        return json.loads(self._kubectl("get", "deployment", target, "-o", "json"))

    def targets(self) -> list[str]:
        data = json.loads(self._kubectl("get", "deployments", "-l", self.cfg.selector, "-o", "json"))
        return [item["metadata"]["name"] for item in data.get("items", [])]

    def observe(self, target: str) -> list[Signal]:
        dep = self._deployment(target)
        desired = dep["spec"].get("replicas", 1)
        ready = dep.get("status", {}).get("readyReplicas", 0) or 0
        match = dep["spec"]["selector"].get("matchLabels", {})
        selector = ",".join(f"{k}={v}" for k, v in match.items())
        pods = json.loads(self._kubectl("get", "pods", "-l", selector, "-o", "json")).get("items", [])
        restarts, reasons = 0, set()
        for pod in pods:
            for cs in pod.get("status", {}).get("containerStatuses", []) or []:
                restarts += cs.get("restartCount", 0)
                waiting = (cs.get("state") or {}).get("waiting") or {}
                last = (cs.get("lastState") or {}).get("terminated") or {}
                reasons.update(r for r in (waiting.get("reason"), last.get("reason")) if r)
        if "OOMKilled" in reasons:
            state = "oomkilled"
        elif reasons & {"CrashLoopBackOff", "Error"}:
            state = "crashloop"
        elif reasons & {"ImagePullBackOff", "ErrImagePull"}:
            state = "image_pull_error"
        else:
            state = "running" if ready >= desired else "degraded"
        revision = int(dep["metadata"].get("annotations", {}).get("deployment.kubernetes.io/revision", "1"))
        sig = [
            Signal(target, "state", state),
            Signal(target, "restarts", restarts),
            Signal(target, "health", ready >= desired and desired > 0, source="readiness"),
            Signal(target, "replicas", desired),
            Signal(target, "revision", revision),
        ]
        try:
            logs = self._kubectl("logs", f"deployment/{target}", "--all-containers", "--tail", "15")
            sig += [Signal(target, "log", line, source="logs") for line in logs.splitlines() if line.strip()]
        except RuntimeError_:
            pass
        return sig

    def snapshot(self, target: str) -> dict[str, Any]:
        dep = self._deployment(target)
        containers = dep["spec"]["template"]["spec"]["containers"]
        first = (containers[0].get("resources", {}).get("limits", {}) or {}).get("memory") if containers else None
        return {
            "memory_mb": parse_mem_mb(first),
            "replicas": dep["spec"].get("replicas", 1),
            "revision": int(dep["metadata"].get("annotations", {}).get("deployment.kubernetes.io/revision", "1")),
            "memory_limits": {c["name"]: (c.get("resources", {}).get("limits", {}) or {}).get("memory") for c in containers},
        }

    def _apply(self, action: Action) -> str:
        t = action.target
        if action.name == "restart":
            self._kubectl("rollout", "restart", f"deployment/{t}")
            return f"kubectl rollout restart deployment/{t}"
        if action.name == "scale":
            n = int(action.params["replicas"])
            self._kubectl("scale", f"deployment/{t}", f"--replicas={n}")
            return f"kubectl scale deployment/{t} --replicas={n}"
        if action.name == "raise_memory_limit":
            mb = int(action.params["memory_mb"])
            self._kubectl("set", "resources", f"deployment/{t}", f"--limits=memory={mb}Mi")
            return f"kubectl set resources deployment/{t} --limits=memory={mb}Mi"
        if action.name == "rollback":
            self._kubectl("rollout", "undo", f"deployment/{t}")
            return f"kubectl rollout undo deployment/{t}"
        raise RuntimeError_(f"unhandled action {action.name}")

    def restore(self, target: str, snapshot: dict[str, Any], action: Action) -> str:
        t = action.target
        if action.name == "scale":
            self._kubectl("scale", f"deployment/{t}", f"--replicas={snapshot['replicas']}")
            return f"scaled {t} back to {snapshot['replicas']}"
        if action.name == "raise_memory_limit":
            done = []
            for container, limit in snapshot["memory_limits"].items():
                if limit:
                    self._kubectl("set", "resources", f"deployment/{t}", "-c", container, f"--limits=memory={limit}")
                    done.append(f"{container}={limit}")
            return f"restored memory limits {', '.join(done) or '(none set)'}"
        if action.name == "rollback":
            self._kubectl("rollout", "undo", f"deployment/{t}", f"--to-revision={snapshot['revision']}")
            return f"re-applied revision {snapshot['revision']} of {t}"
        return f"{action.name} is not state-changing; nothing to restore"


def parse_mem_mb(value: str | None) -> int | None:
    """Parse Kubernetes quantities like 128Mi, 1Gi, 500M into MiB."""
    if not value:
        return None
    units = {"Ki": 1 / 1024, "Mi": 1, "Gi": 1024, "K": 1000 / 1024**2, "M": 1000**2 / 1024**2, "G": 1000**3 / 1024**2}
    for suffix in ("Ki", "Mi", "Gi", "K", "M", "G"):
        if value.endswith(suffix):
            return int(float(value[: -len(suffix)]) * units[suffix])
    return int(int(value) / 1024**2)
