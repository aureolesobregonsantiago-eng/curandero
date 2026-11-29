from pathlib import Path

from curandero import config as config_mod
from curandero.cli import main
from curandero.engine import Engine
from curandero.ledger import Ledger
from curandero.models import Outcome
from curandero.runtimes.sim import SimRuntime, SimService


def broken(fault="hang", **kw):
    rt = SimRuntime([SimService("api")])
    rt.inject("api", fault, **kw)
    return rt


def test_suggest_mode_changes_nothing(cfg):
    cfg.agent.mode = "suggest"
    rt = broken("bad_deploy")
    (r,) = Engine(cfg, rt, ledger=Ledger(None)).tick()
    assert r.outcome is Outcome.SUGGESTED
    assert not any(a.applied for a in r.attempts) and rt.services["api"].revision == 2


def test_observe_mode_only_records(cfg):
    cfg.agent.mode = "observe"
    (r,) = Engine(cfg, broken(), ledger=Ledger(None)).tick()
    assert r.outcome is Outcome.SUGGESTED and r.attempts == []


def test_flapping_target_is_escalated_not_restarted_again(cfg):
    cfg.policy.cooldown_seconds = 600
    rt = broken()
    engine = Engine(cfg, rt, ledger=Ledger(None))
    assert engine.tick()[0].outcome is Outcome.HEALED
    rt.inject("api", "hang")
    (r,) = engine.tick()
    assert r.outcome is Outcome.ESCALATED and r.attempts == []


def test_unsupported_action_is_skipped_not_crashed(cfg):
    rt = broken("bad_deploy")
    rt.supported_actions = frozenset({"restart"})
    (r,) = Engine(cfg, rt, ledger=Ledger(None)).tick()
    assert r.outcome is Outcome.FAILED
    assert r.attempts[-1].decision.startswith("blocked:sim runtime cannot rollback")


def test_example_config_is_valid():
    cfg = config_mod.load(Path(__file__).parents[1] / "src/curandero/example.toml")
    assert cfg.agent.runtime == "docker"


def test_unknown_config_key_rejected():
    import pytest

    with pytest.raises(config_mod.ConfigError):
        config_mod.from_dict({"policy": {"max_rsik": 3}})


def test_cli_demo_and_ledger_roundtrip(tmp_path, capsys):
    assert main(["demo", "-q"]) == 0
    cfgfile = tmp_path / "c.toml"
    ledger = tmp_path / "ledger.jsonl"
    cfgfile.write_text(f'[agent]\nruntime = "sim"\nledger = "{ledger}"\ninterval_seconds = 0\n')
    assert main(["run", "-c", str(cfgfile), "--once"]) == 0
    assert main(["ledger", "verify", "--ledger", str(ledger)]) == 0
    capsys.readouterr()


def test_report_renders(tmp_path, cfg, capsys):
    led = Ledger(tmp_path / "l.jsonl")
    (r,) = Engine(cfg, broken(), ledger=led).tick()
    assert main(["report", r.incident.id, "--ledger", str(tmp_path / "l.jsonl")]) == 0
    out = capsys.readouterr().out
    assert "# Incident" in out and "restart" in out and "verified" in out


def test_escalated_incident_is_not_retried_every_tick(cfg):
    rt = broken("dependency_down")
    engine = Engine(cfg, rt, ledger=Ledger(None))
    assert engine.tick()[0].outcome is Outcome.ESCALATED
    assert engine.tick() == [] and engine.tick() == []  # quiet while a human owns it
    rt.services["api"].faults.clear()
    assert engine.tick() == [] and "api" not in engine.open  # healthy again: incident closed
    rt.inject("api", "hang")
    assert engine.tick()[0].outcome is Outcome.HEALED  # a new failure is handled normally


def test_missing_config_is_a_clean_error(capsys):
    assert main(["run", "-c", "/nope/curandero.toml", "--once"]) == 2
    assert "file not found" in capsys.readouterr().err
