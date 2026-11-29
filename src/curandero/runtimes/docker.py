"""Docker runtime: drives the docker CLI. Opt-in per container via a label."""

from __future__ import annotations

import json
import subprocess
from collections.abc import Callable
from typing import Any

from curandero.config import DockerConfig
from curandero.models import Action, Signal
from curandero.probes import http_health
from curandero.runtimes.base import Runtime, RuntimeError_

Runner = Callable[[list[str]], str]


def subprocess_runner(args: list[str]) -> str:
    proc = subprocess.run(args, capture_output=True, text=True, timeout=60)
    if proc.returncode != 0:
        raise RuntimeError_(f"{' '.join(args[:3])}: {proc.stderr.strip() or proc.stdout.strip()}")
    return proc.stdout + proc.stderr


class DockerRuntime(Runtime):
    name = "docker"
    # Rollback and scale need an orchestrator; use the Kubernetes runtime for those.
    supported_actions = frozenset({"restart", "raise_memory_limit"})

    def __init__(self, cfg: DockerConfig, run: Runner = subprocess_runner, probe=http_health):
        self.cfg = cfg
        self.run = run
        self.probe = probe

    def targets(self) -> list[str]:
        out = self.run(["docker", "ps", "-a", "--filter", f"label={self.cfg.label}", "--format", "{{.Names}}"])
        return [line.strip() for line in out.splitlines() if line.strip()]

    def _inspect(self, target: str) -> dict[str, Any]:
        return json.loads(self.run(["docker", "inspect", target]))[0]

    def observe(self, target: str) -> list[Signal]:
        info = self._inspect(target)
        st = info.get("State", {})
        status = st.get("Status", "unknown")
        if st.get("OOMKilled"):
            state = "oomkilled"
        elif status == "restarting" or (status == "exited" and st.get("ExitCode", 0) != 0):
            state = "crashloop"
        else:
            state = status
        sig = [
            Signal(target, "state", state),
            Signal(target, "restarts", int(info.get("RestartCount", 0))),
            Signal(target, "exit_code", st.get("ExitCode", 0)),
        ]
        labels = info.get("Config", {}).get("Labels") or {}
        health = (st.get("Health") or {}).get("Status")
        if labels.get("curandero.health-url") and state == "running":
            sig += self.probe(target, labels["curandero.health-url"])
        elif health in ("healthy", "unhealthy"):
            sig.append(Signal(target, "health", health == "healthy", source="docker-healthcheck"))
        else:
            sig.append(Signal(target, "health", state == "running", source="docker-state"))
        if state == "running":
            try:
                stats = json.loads(self.run(["docker", "stats", "--no-stream", "--format", "{{json .}}", target]))
                sig.append(Signal(target, "memory_pct", float(stats["MemPerc"].rstrip("%")), source="docker-stats"))
                sig.append(Signal(target, "cpu_pct", float(stats["CPUPerc"].rstrip("%")), source="docker-stats"))
            except (RuntimeError_, ValueError, KeyError):
                pass
        try:
            logs = self.run(["docker", "logs", "--tail", "15", target])
            sig += [Signal(target, "log", line, source="logs") for line in logs.splitlines()[-15:] if line.strip()]
        except RuntimeError_:
            pass
        return sig

    def snapshot(self, target: str) -> dict[str, Any]:
        info = self._inspect(target)
        host = info.get("HostConfig", {})
        return {
            "memory_bytes": int(host.get("Memory") or 0),
            "memory_swap_bytes": int(host.get("MemorySwap") or 0),
            "memory_mb": int(host.get("Memory") or 0) // (1024 * 1024) or None,
            "running": info.get("State", {}).get("Running", False),
        }

    def _apply(self, action: Action) -> str:
        t = action.target
        if action.name == "restart":
            self.run(["docker", "restart", "-t", "10", t])
            return f"docker restart {t}"
        if action.name == "raise_memory_limit":
            mb = int(action.params["memory_mb"])
            self.run(["docker", "update", "--memory", f"{mb}m", "--memory-swap", f"{mb}m", t])
            self.run(["docker", "restart", "-t", "10", t])
            return f"docker update --memory {mb}m {t} && docker restart {t}"
        raise RuntimeError_(f"unhandled action {action.name}")

    def restore(self, target: str, snapshot: dict[str, Any], action: Action) -> str:
        if action.name != "raise_memory_limit":
            return f"{action.name} is not state-changing; nothing to restore"
        mem = snapshot.get("memory_bytes", 0)
        if mem:
            swap = snapshot.get("memory_swap_bytes") or mem
            self.run(["docker", "update", "--memory", str(mem), "--memory-swap", str(swap), target])
            return f"restored memory limit of {target} to {mem // (1024 * 1024)}Mi"
        return f"nothing to restore on {target}"
