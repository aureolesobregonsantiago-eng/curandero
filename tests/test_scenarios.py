import pytest

from curandero.simulate import bundled_scenarios, load_scenario, run_scenario

SCENARIOS = bundled_scenarios()


def test_bundle_is_not_empty():
    assert len(SCENARIOS) >= 7


@pytest.mark.parametrize("path", SCENARIOS, ids=[p.stem for p in SCENARIOS])
def test_bundled_scenario_passes(path):
    result = run_scenario(load_scenario(path))
    assert result.passed, result.failures


def test_self_correction_records_failed_then_successful_attempt():
    path = next(p for p in SCENARIOS if "self-correct" in p.stem)
    (receipt,) = run_scenario(load_scenario(path)).receipts
    first, second = [a for a in receipt.attempts if a.applied]
    assert first.hypothesis.action.name == "restart" and first.verified is False and first.rolled_back
    assert second.hypothesis.action.name == "rollback" and second.verified is True


def test_simulator_catches_a_bad_policy():
    """A policy that forbids rollbacks must FAIL the bad-deploy scenario: that is the point of simulate."""
    path = next(p for p in SCENARIOS if "self-correct" in p.stem)
    result = run_scenario(load_scenario(path), {"policy": {"allowed_actions": ["restart"]}})
    assert not result.passed
    assert any("outcome" in f for f in result.failures)
