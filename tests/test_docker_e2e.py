"""End-to-end through the real CLI + DockerRuntime + subprocess, against a fake docker binary."""

import json
import os
from pathlib import Path

import pytest

from curandero.cli import main
from curandero.ledger import Ledger

FAKES = Path(__file__).parent / "fakes"


@pytest.fixture
def fake_docker(tmp_path, monkeypatch):
    state = tmp_path / "docker.json"
    monkeypatch.setenv("PATH", f"{FAKES}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_DOCKER_STATE", str(state))
    return state


def write_cfg(tmp_path):
    ledger = tmp_path / "ledger.jsonl"
    cfg = tmp_path / "c.toml"
    cfg.write_text(
        f'[agent]\nruntime = "docker"\ninterval_seconds = 0\nledger = "{ledger}"\n'
        "[verify]\nchecks = 2\ninterval_seconds = 0.01\ntimeout_seconds = 2\n"
    )
    return cfg, ledger


def test_hung_container_is_restarted_and_verified(tmp_path, fake_docker, capsys):
    fake_docker.write_text(json.dumps({"demo-api-1": {"status": "running", "oom": False, "hung": True, "restarts": 0, "memory_mb": 64}}))
    cfg, ledger = write_cfg(tmp_path)
    assert main(["run", "-c", str(cfg), "--once"]) == 0
    (entry,) = Ledger(ledger).entries()
    assert entry["outcome"] == "healed"
    assert entry["attempts"][0]["hypothesis"]["action"]["name"] == "restart"
    assert json.loads(fake_docker.read_text())["demo-api-1"]["hung"] is False
    assert "HEALED" in capsys.readouterr().out


def test_oom_container_gets_more_memory(tmp_path, fake_docker):
    fake_docker.write_text(
        json.dumps({"demo-api-1": {"status": "exited", "oom": True, "hung": False, "restarts": 3, "memory_mb": 64, "needs_mb": 200}})
    )
    cfg, ledger = write_cfg(tmp_path)
    assert main(["run", "-c", str(cfg), "--once"]) == 0
    (entry,) = Ledger(ledger).entries()
    assert entry["outcome"] == "healed"
    assert entry["attempts"][0]["hypothesis"]["action"]["params"] == {"memory_mb": 256}
    assert json.loads(fake_docker.read_text())["demo-api-1"]["memory_mb"] == 256
    assert main(["ledger", "verify", "--ledger", str(ledger)]) == 0
