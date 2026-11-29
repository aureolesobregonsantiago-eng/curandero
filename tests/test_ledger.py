import json

from curandero.ledger import GENESIS, Ledger
from curandero.models import Action, Attempt, Hypothesis, Incident, Outcome, Receipt


def receipt(applied=True, verified=True):
    h = Hypothesis("x", 0.9, Action("restart", "api"))
    return Receipt(
        Incident("api", "unhealthy", []), "rules", [Attempt(h, "allowed", applied=applied, verified=verified)], Outcome.HEALED, 0, 1
    )


def test_chain_and_verify(tmp_path):
    led = Ledger(tmp_path / "l.jsonl")
    a = led.append(receipt())
    b = led.append(receipt())
    assert a.prev_hash == GENESIS and b.prev_hash == a.hash
    assert led.verify()[0]


def test_tampering_is_detected(tmp_path):
    path = tmp_path / "l.jsonl"
    led = Ledger(path)
    led.append(receipt())
    led.append(receipt())
    lines = path.read_text().splitlines()
    first = json.loads(lines[0])
    first["outcome"] = "escalated"
    path.write_text("\n".join([json.dumps(first), lines[1]]) + "\n")
    ok, msg = led.verify()
    assert not ok and "entry 0" in msg


def test_deletion_is_detected(tmp_path):
    path = tmp_path / "l.jsonl"
    led = Ledger(path)
    for _ in range(3):
        led.append(receipt())
    lines = path.read_text().splitlines()
    path.write_text("\n".join([lines[0], lines[2]]) + "\n")
    assert not led.verify()[0]


def test_trust_stats():
    led = Ledger(None)
    led.append(receipt(verified=True))
    led.append(receipt(verified=False))
    led.append(receipt(applied=False))
    assert led.trust()["restart"] == {"applied": 2, "verified": 1, "success_rate": 0.5}
