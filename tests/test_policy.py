from curandero.config import PolicyConfig
from curandero.models import Action
from curandero.policy import Policy


def test_protected_target_blocked():
    p = Policy(PolicyConfig(protected=["db"]))
    assert not p.evaluate(Action("restart", "db"), 0).allowed


def test_escalate_always_allowed_even_on_protected():
    p = Policy(PolicyConfig(protected=["db"]))
    assert p.evaluate(Action("escalate", "db"), 0).allowed


def test_risk_ceiling():
    p = Policy(PolicyConfig(max_risk=2))
    d = p.evaluate(Action("rollback", "api"), 0)
    assert not d.allowed and "risk" in d.reason


def test_param_limits():
    p = Policy(PolicyConfig(max_replicas=3, max_memory_mb=512))
    assert not p.evaluate(Action("scale", "api", {"replicas": 9}), 0).allowed
    assert not p.evaluate(Action("raise_memory_limit", "api", {"memory_mb": 4096}), 0).allowed
    assert p.evaluate(Action("scale", "api", {"replicas": 3}), 0).allowed


def test_rate_limit_window_slides():
    p = Policy(PolicyConfig(max_actions_per_hour=2))
    p.record_action(0)
    p.record_action(10)
    assert not p.evaluate(Action("restart", "api"), 20).allowed
    assert p.evaluate(Action("restart", "api"), 3700).allowed


def test_flapping():
    p = Policy(PolicyConfig(cooldown_seconds=300))
    p.record_healed("api", 100)
    assert p.is_flapping("api", 200)
    assert not p.is_flapping("api", 500)
    assert not p.is_flapping("other", 200)
