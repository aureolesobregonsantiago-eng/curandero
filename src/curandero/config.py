"""Configuration loaded from TOML (stdlib tomllib, zero dependencies)."""

from __future__ import annotations

import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any

MODES = ("observe", "suggest", "auto")


@dataclass
class AgentConfig:
    runtime: str = "sim"  # docker | kubernetes | sim
    mode: str = "auto"  # observe | suggest | auto
    interval_seconds: float = 5.0
    ledger: str = ".curandero/ledger.jsonl"


@dataclass
class PolicyConfig:
    allowed_actions: list[str] = field(default_factory=lambda: ["restart", "scale", "raise_memory_limit", "rollback", "escalate"])
    max_risk: int = 3
    max_attempts_per_incident: int = 3
    max_actions_per_hour: int = 10
    cooldown_seconds: float = 60.0
    max_replicas: int = 5
    max_memory_mb: int = 1024
    protected: list[str] = field(default_factory=list)


@dataclass
class VerifyConfig:
    checks: int = 3  # consecutive healthy observations required
    interval_seconds: float = 5.0
    timeout_seconds: float = 60.0


@dataclass
class SLOConfig:
    latency_p95_ms: float = 500.0
    error_rate: float = 0.05
    memory_pct: float = 95.0
    restarts: int = 3


@dataclass
class LLMConfig:
    provider: str = "none"  # none | openai | anthropic | ollama  (openai = any OpenAI-compatible API)
    model: str = ""
    base_url: str = ""
    api_key_env: str = ""
    timeout_seconds: float = 30.0
    redact: bool = True


@dataclass
class DockerConfig:
    label: str = "curandero.enable=true"


@dataclass
class KubernetesConfig:
    namespace: str = "default"
    selector: str = "curandero.io/enabled=true"
    context: str = ""


@dataclass
class PrometheusQuery:
    target: str
    kind: str  # latency_p95_ms | error_rate | ...
    query: str


@dataclass
class PrometheusConfig:
    url: str = ""
    queries: list[PrometheusQuery] = field(default_factory=list)


@dataclass
class Config:
    agent: AgentConfig = field(default_factory=AgentConfig)
    policy: PolicyConfig = field(default_factory=PolicyConfig)
    verify: VerifyConfig = field(default_factory=VerifyConfig)
    slo: SLOConfig = field(default_factory=SLOConfig)
    llm: LLMConfig = field(default_factory=LLMConfig)
    docker: DockerConfig = field(default_factory=DockerConfig)
    kubernetes: KubernetesConfig = field(default_factory=KubernetesConfig)
    prometheus: PrometheusConfig = field(default_factory=PrometheusConfig)


class ConfigError(ValueError):
    pass


def _build(cls: type, data: dict[str, Any], section: str) -> Any:
    known = {f.name for f in fields(cls)}
    unknown = set(data) - known
    if unknown:
        raise ConfigError(f"[{section}] unknown keys: {', '.join(sorted(unknown))}")
    return cls(**data)


def from_dict(data: dict[str, Any]) -> Config:
    cfg = Config()
    simple = {
        "agent": AgentConfig,
        "policy": PolicyConfig,
        "verify": VerifyConfig,
        "slo": SLOConfig,
        "llm": LLMConfig,
        "docker": DockerConfig,
        "kubernetes": KubernetesConfig,
    }
    unknown = set(data) - set(simple) - {"prometheus"}
    if unknown:
        raise ConfigError(f"unknown sections: {', '.join(sorted(unknown))}")
    for name, cls in simple.items():
        if name in data:
            setattr(cfg, name, _build(cls, data[name], name))
    if "prometheus" in data:
        prom = dict(data["prometheus"])
        queries = [_build(PrometheusQuery, q, "prometheus.queries") for q in prom.pop("queries", [])]
        cfg.prometheus = PrometheusConfig(queries=queries, **prom)
    validate(cfg)
    return cfg


def validate(cfg: Config) -> None:
    if cfg.agent.mode not in MODES:
        raise ConfigError(f"agent.mode must be one of {MODES}")
    if cfg.agent.runtime not in ("docker", "kubernetes", "sim"):
        raise ConfigError("agent.runtime must be docker, kubernetes or sim")
    if cfg.llm.provider not in ("none", "openai", "anthropic", "ollama"):
        raise ConfigError("llm.provider must be none, openai, anthropic or ollama")
    if cfg.policy.max_attempts_per_incident < 1:
        raise ConfigError("policy.max_attempts_per_incident must be >= 1")


def load(path: str | Path | None) -> Config:
    if path is None:
        return Config()
    with open(path, "rb") as fh:
        return from_dict(tomllib.load(fh))
