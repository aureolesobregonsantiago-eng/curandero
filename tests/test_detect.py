from curandero.config import SLOConfig
from curandero.detect import Detector
from curandero.models import Signal


def sig(kind, value):
    return Signal("svc", kind, value)


def test_oom_wins_over_unhealthy():
    inc = Detector(SLOConfig()).detect("svc", [sig("state", "oomkilled"), sig("health", False)])
    assert inc.kind == "oom" and inc.severity == "critical"


def test_healthy_service_has_no_incident():
    d = Detector(SLOConfig())
    assert d.detect("svc", [sig("state", "running"), sig("health", True), sig("latency_p95_ms", 90)]) is None


def test_latency_breach():
    inc = Detector(SLOConfig(latency_p95_ms=200)).detect("svc", [sig("health", True), sig("latency_p95_ms", 450)])
    assert inc.kind == "slo_breach"


def test_restart_delta_detects_crash_loop_even_if_state_looks_running():
    d = Detector(SLOConfig(restarts=3))
    assert d.detect("svc", [sig("state", "running"), sig("restarts", 1)]) is None
    inc = d.detect("svc", [sig("state", "running"), sig("restarts", 5)])
    assert inc.kind == "crash_loop"


def test_exit_code_137_is_oom():
    assert Detector(SLOConfig()).detect("svc", [sig("state", "exited"), sig("exit_code", 137)]).kind == "oom"
