import json

from curandero.config import PolicyConfig
from curandero.diagnosis.llm import LLMDiagnoser, parse_hypotheses, redact
from curandero.diagnosis.rules import RuleDiagnoser
from curandero.engine import Engine
from curandero.ledger import Ledger
from curandero.models import Incident, Outcome, Signal
from curandero.runtimes.sim import SimRuntime, SimService


class FakeProvider:
    name = "fake"

    def __init__(self, reply):
        self.reply = reply
        self.prompts = []

    def complete(self, system, user):
        self.prompts.append(user)
        if isinstance(self.reply, Exception):
            raise self.reply
        return self.reply


def reply(*hyps):
    return "Sure! ```json\n" + json.dumps({"hypotheses": list(hyps)}) + "\n```"


def test_parse_validates_and_clamps():
    text = reply(
        {"cause": "load", "confidence": 3, "action": {"name": "scale", "params": {"replicas": 99}}},
        {"cause": "evil", "confidence": 1, "action": {"name": "kubectl_delete_namespace"}},
        {"cause": "mem", "confidence": 0.4, "action": {"name": "raise_memory_limit", "params": {"memory_mb": 10**6}}},
    )
    hyps = parse_hypotheses(text, "api", PolicyConfig(max_replicas=5, max_memory_mb=1024))
    assert [h.action.name for h in hyps] == ["scale", "raise_memory_limit"]
    assert hyps[0].action.params == {"replicas": 5} and hyps[0].confidence == 1.0
    assert hyps[1].action.params == {"memory_mb": 1024}
    assert all(h.action.target == "api" for h in hyps)


def test_garbage_falls_back_to_rules():
    policy = PolicyConfig()
    d = LLMDiagnoser(FakeProvider("I think you should restart it"), RuleDiagnoser(policy), policy)
    diag = d.diagnose(Incident("api", "unhealthy", [Signal("api", "health", False)]), {}, [])
    assert diag.engine == "llm:fake+rules-fallback" and diag.hypotheses[0].action.name == "restart"


def test_provider_outage_falls_back_to_rules():
    policy = PolicyConfig()
    d = LLMDiagnoser(FakeProvider(TimeoutError("boom")), RuleDiagnoser(policy), policy)
    assert d.diagnose(Incident("api", "unhealthy", []), {}, []).engine.endswith("rules-fallback")


def test_redaction():
    out = redact("db at 10.0.3.7 user ana@corp.io password=hunter2 Bearer abc.def token sk-" + "a" * 40)
    assert "10.0.3.7" not in out and "ana@corp.io" not in out and "hunter2" not in out and "aaaa" not in out


def test_engine_uses_llm_plan_and_feeds_back_failures(cfg):
    # LLM wrongly insists on restart first, then proposes rollback once it sees the failure.
    provider = FakeProvider(
        reply(
            {"cause": "flaky", "confidence": 0.9, "action": {"name": "restart"}},
            {"cause": "bad release", "confidence": 0.6, "action": {"name": "rollback"}},
        )
    )
    rt = SimRuntime([SimService("payments")])
    rt.inject("payments", "bad_deploy")
    engine = Engine(cfg, rt, diagnoser=LLMDiagnoser(provider, RuleDiagnoser(cfg.policy), cfg.policy), ledger=Ledger(None))
    (r,) = engine.tick()
    assert r.outcome is Outcome.HEALED and r.diagnosis_engine == "llm:fake"
    assert [a.hypothesis.action.name for a in r.attempts] == ["restart", "rollback"]
    assert "restart()" in provider.prompts[1]  # second prompt carries the failed attempt
