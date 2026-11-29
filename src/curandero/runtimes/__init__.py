"""Runtimes: the only layer that touches real infrastructure."""

from curandero.runtimes.base import Runtime, RuntimeError_, UnsupportedAction

__all__ = ["Runtime", "RuntimeError_", "UnsupportedAction", "build_runtime"]


def build_runtime(cfg, scenario=None) -> Runtime:
    kind = cfg.agent.runtime
    if kind == "docker":
        from curandero.runtimes.docker import DockerRuntime

        return DockerRuntime(cfg.docker)
    if kind == "kubernetes":
        from curandero.runtimes.kubernetes import KubernetesRuntime

        return KubernetesRuntime(cfg.kubernetes)
    from curandero.runtimes.sim import SimRuntime

    return SimRuntime.from_scenario(scenario) if scenario else SimRuntime.demo()
