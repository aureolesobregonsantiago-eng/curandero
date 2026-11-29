"""Optional LLM diagnosis with a pluggable provider.

Safety model: the LLM never gets write access. It may only *rank hypotheses*
that name an action from a fixed catalog. Every proposal is schema-validated,
clamped by policy, executed by the runtime layer, and verified afterwards.
If the provider is down, slow, or returns garbage, we fall back to rules.
"""

from __future__ import annotations

import json
import os
import re
import urllib.request
from typing import Any, Protocol

from curandero.config import LLMConfig, PolicyConfig
from curandero.models import ACTION_CATALOG, Action, Attempt, Diagnosis, Hypothesis, Incident

SYSTEM = (
    "You are an SRE remediation planner. Given an incident and its evidence, return ONLY JSON: "
    '{"hypotheses":[{"cause":str,"confidence":0..1,"action":{"name":str,"params":{}},"rationale":str}]}. '
    "Allowed action names and params: restart {}, scale {replicas:int}, raise_memory_limit {memory_mb:int}, "
    "rollback {}, escalate {} (use escalate when the fix is outside this service). "
    "Rank by likelihood. Never repeat an action listed under failed_attempts."
)

_REDACTIONS = [
    (re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"), "<ip>"),
    (re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+"), "<email>"),
    (re.compile(r"(?i)(bearer\s+)[\w.\-]+"), r"\1<token>"),
    (re.compile(r"(?i)\b(password|passwd|secret|token|api[_-]?key)\s*[=:]\s*\S+"), r"\1=<redacted>"),
    (re.compile(r"\b[A-Za-z0-9+/_\-]{32,}\b"), "<redacted>"),
]


def redact(text: str) -> str:
    for pattern, repl in _REDACTIONS:
        text = pattern.sub(repl, text)
    return text


class Provider(Protocol):
    name: str

    def complete(self, system: str, user: str) -> str: ...


def _post(url: str, payload: dict, headers: dict[str, str], timeout: float) -> dict:
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"refusing non-http LLM endpoint: {url}")
    req = urllib.request.Request(  # noqa: S310 (scheme checked above)
        url, data=json.dumps(payload).encode(), headers={"content-type": "application/json", **headers}
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:  # noqa: S310
        return json.loads(resp.read())


class OpenAICompatible:
    """OpenAI, Ollama, xAI, Groq, vLLM, LM Studio... anything speaking /chat/completions."""

    def __init__(self, base_url: str, model: str, api_key: str | None, timeout: float, name: str = "openai"):
        self.base_url, self.model, self.api_key, self.timeout, self.name = base_url.rstrip("/"), model, api_key, timeout, name

    def complete(self, system: str, user: str) -> str:
        headers = {"authorization": f"Bearer {self.api_key}"} if self.api_key else {}
        messages = [{"role": "system", "content": system}, {"role": "user", "content": user}]
        body = {"model": self.model, "temperature": 0, "messages": messages}
        data = _post(f"{self.base_url}/chat/completions", body, headers, self.timeout)
        return data["choices"][0]["message"]["content"]


class Anthropic:
    name = "anthropic"

    def __init__(self, model: str, api_key: str | None, timeout: float, base_url: str = "https://api.anthropic.com"):
        self.model, self.api_key, self.timeout, self.base_url = model, api_key, timeout, base_url.rstrip("/")

    def complete(self, system: str, user: str) -> str:
        headers = {"x-api-key": self.api_key or "", "anthropic-version": "2023-06-01"}
        body = {"model": self.model, "max_tokens": 800, "system": system, "messages": [{"role": "user", "content": user}]}
        data = _post(f"{self.base_url}/v1/messages", body, headers, self.timeout)
        return "".join(part.get("text", "") for part in data.get("content", []))


def make_provider(cfg: LLMConfig) -> Provider:
    key = os.environ.get(cfg.api_key_env) if cfg.api_key_env else None
    if cfg.provider == "anthropic":
        return Anthropic(
            cfg.model or "claude-sonnet-4-5",
            key or os.environ.get("ANTHROPIC_API_KEY"),
            cfg.timeout_seconds,
            cfg.base_url or "https://api.anthropic.com",
        )
    if cfg.provider == "ollama":
        return OpenAICompatible(cfg.base_url or "http://localhost:11434/v1", cfg.model or "llama3.1", key, cfg.timeout_seconds, "ollama")
    return OpenAICompatible(
        cfg.base_url or "https://api.openai.com/v1",
        cfg.model or "gpt-4o-mini",
        key or os.environ.get("OPENAI_API_KEY"),
        cfg.timeout_seconds,
        "openai",
    )


def parse_hypotheses(text: str, target: str, policy: PolicyConfig) -> list[Hypothesis]:
    match = re.search(r"\{.*\}", text, re.S)
    if not match:
        return []
    try:
        raw = json.loads(match.group(0)).get("hypotheses", [])
    except (json.JSONDecodeError, AttributeError):
        return []
    out: list[Hypothesis] = []
    for item in raw if isinstance(raw, list) else []:
        try:
            act = item["action"]
            name = str(act["name"])
            params = act.get("params") or {}
            if name not in ACTION_CATALOG or not isinstance(params, dict):
                continue
            clean: dict[str, Any] = {}
            if name == "scale":
                clean["replicas"] = max(1, min(int(params["replicas"]), policy.max_replicas))
            elif name == "raise_memory_limit":
                clean["memory_mb"] = max(64, min(int(params["memory_mb"]), policy.max_memory_mb))
            conf = max(0.0, min(float(item.get("confidence", 0.5)), 1.0))
            out.append(
                Hypothesis(
                    str(item.get("cause", "unspecified"))[:200], conf, Action(name, target, clean), str(item.get("rationale", ""))[:500]
                )
            )
        except (KeyError, TypeError, ValueError):
            continue
    out.sort(key=lambda h: h.confidence, reverse=True)
    return out


class LLMDiagnoser:
    def __init__(self, provider: Provider, fallback, policy: PolicyConfig, redact: bool = True):
        self.provider, self.fallback, self.policy, self.redact = provider, fallback, policy, redact

    def build_prompt(self, incident: Incident, facts: dict[str, Any], failed: list[Attempt]) -> str:
        evidence = [f"{s.kind}={s.value}" for s in incident.evidence][-40:]
        doc = {
            "target": incident.target,
            "incident_kind": incident.kind,
            "facts": facts,
            "evidence": evidence,
            "failed_attempts": [{"action": a.hypothesis.action.key(), "detail": a.detail} for a in failed],
            "limits": {"max_replicas": self.policy.max_replicas, "max_memory_mb": self.policy.max_memory_mb},
        }
        text = json.dumps(doc, default=str, indent=1)
        return redact(text) if self.redact else text

    def diagnose(self, incident: Incident, facts: dict[str, Any], failed: list[Attempt]) -> Diagnosis:
        engine = f"llm:{self.provider.name}"
        try:
            hyps = parse_hypotheses(
                self.provider.complete(SYSTEM, self.build_prompt(incident, facts, failed)), incident.target, self.policy
            )
        except Exception:  # network, auth, timeout, malformed body: never let the LLM break healing
            hyps = []
        if hyps:
            return Diagnosis(incident.id, hyps, engine=engine)
        fb = self.fallback.diagnose(incident, facts, failed)
        return Diagnosis(incident.id, fb.hypotheses, engine=f"{engine}+rules-fallback")
