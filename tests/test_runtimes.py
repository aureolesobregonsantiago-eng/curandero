import json

import pytest

from curandero.config import DockerConfig, KubernetesConfig
from curandero.engine import Engine
from curandero.ledger import Ledger
from curandero.models import Action, Outcome
from curandero.runtimes.base import UnsupportedAction
from curandero.runtimes.docker import DockerRuntime
from curandero.runtimes.kubernetes import KubernetesRuntime, parse_mem_mb


class FakeRunner:
    def __init__(self, responses):
        self.responses = responses
        self.calls = []

    def __call__(self, args):
        self.calls.append(args)
        for key, value in self.responses.items():
            if key in " ".join(args):
                return value(args) if callable(value) else value
        return ""


def docker_inspect(oom=True, mem=256):
    return json.dumps(
        [
            {
                "State": {"Status": "exited" if oom else "running", "OOMKilled": oom, "ExitCode": 137 if oom else 0, "Running": not oom},
                "RestartCount": 4,
                "Config": {"Labels": {}},
                "HostConfig": {"Memory": mem * 1024 * 1024, "MemorySwap": mem * 1024 * 1024},
            }
        ]
    )


def test_docker_observe_oom_and_raise_memory():
    run = FakeRunner({"docker inspect": docker_inspect(), "docker logs": "Killed\n"})
    rt = DockerRuntime(DockerConfig(), run=run)
    kinds = {s.kind: s.value for s in rt.observe("api") if s.kind != "log"}
    assert kinds["state"] == "oomkilled" and kinds["restarts"] == 4
    assert rt.snapshot("api")["memory_mb"] == 256
    rt.apply(Action("raise_memory_limit", "api", {"memory_mb": 512}))
    assert ["docker", "update", "--memory", "512m", "--memory-swap", "512m", "api"] in run.calls
    rt.restore("api", rt.snapshot("api"), Action("raise_memory_limit", "api", {"memory_mb": 512}))
    assert run.calls[-1][:3] == ["docker", "update", "--memory"]


def test_docker_refuses_rollback():
    rt = DockerRuntime(DockerConfig(), run=FakeRunner({}))
    with pytest.raises(UnsupportedAction):
        rt.apply(Action("rollback", "api"))


def test_docker_http_probe_used_when_labelled():
    info = json.loads(docker_inspect(oom=False))
    info[0]["Config"]["Labels"] = {"curandero.health-url": "http://api:8000/healthz"}
    probed = []

    def probe(target, url):
        probed.append(url)
        from curandero.models import Signal

        return [Signal(target, "health", False, source="http")]

    run = FakeRunner({"docker inspect": json.dumps(info), "docker stats": '{"MemPerc":"10%","CPUPerc":"5%"}'})
    sig = DockerRuntime(DockerConfig(), run=run, probe=probe).observe("api")
    assert probed == ["http://api:8000/healthz"]
    assert [s.value for s in sig if s.kind == "health"] == [False]


def deployment(rev=3, mem="128Mi"):
    return json.dumps(
        {
            "metadata": {"name": "web", "annotations": {"deployment.kubernetes.io/revision": str(rev)}},
            "spec": {
                "replicas": 2,
                "selector": {"matchLabels": {"app": "web"}},
                "template": {"spec": {"containers": [{"name": "web", "resources": {"limits": {"memory": mem}}}]}},
            },
            "status": {"readyReplicas": 0},
        }
    )


PODS = json.dumps(
    {
        "items": [
            {
                "status": {
                    "containerStatuses": [
                        {
                            "restartCount": 7,
                            "state": {"waiting": {"reason": "CrashLoopBackOff"}},
                            "lastState": {"terminated": {"reason": "Error"}},
                        }
                    ]
                }
            }
        ]
    }
)


def k8s_runner():
    return FakeRunner(
        {
            "get deployments": json.dumps({"items": [json.loads(deployment())]}),
            "get deployment web": deployment(),
            "get pods": PODS,
            "logs": "Traceback (most recent call last):\nImportError: no module named fastapi\n",
        }
    )


def test_k8s_observe_crashloop():
    rt = KubernetesRuntime(KubernetesConfig(namespace="shop"), run=k8s_runner())
    assert rt.targets() == ["web"]
    s = {x.kind: x.value for x in rt.observe("web") if x.kind != "log"}
    assert s["state"] == "crashloop" and s["restarts"] == 7 and s["revision"] == 3 and s["health"] is False


def test_k8s_actions_and_restore_commands():
    run = k8s_runner()
    rt = KubernetesRuntime(KubernetesConfig(namespace="shop", context="prod"), run=run)
    snap = rt.snapshot("web")
    assert snap["memory_mb"] == 128 and snap["revision"] == 3
    rt.apply(Action("rollback", "web"))
    rt.restore("web", snap, Action("rollback", "web"))
    assert run.calls[-2][-3:] == ["rollout", "undo", "deployment/web"]
    assert run.calls[-1][-1] == "--to-revision=3"
    assert run.calls[-1][:5] == ["kubectl", "-n", "shop", "--context", "prod"]


def test_k8s_deterministic_crash_goes_straight_to_rollback(cfg):
    run = k8s_runner()
    rt = KubernetesRuntime(KubernetesConfig(), run=run)
    rt.wait = lambda s: None
    cfg.verify.timeout_seconds = 0  # fake cluster never heals; we only care about the plan
    (r,) = Engine(cfg, rt, ledger=Ledger(None)).tick()
    assert r.attempts[0].hypothesis.action.name == "rollback"
    assert r.outcome is Outcome.FAILED and all(a.rolled_back for a in r.attempts if a.applied)


@pytest.mark.parametrize("q,mb", [("128Mi", 128), ("1Gi", 1024), ("512M", 488), (None, None), ("268435456", 256)])
def test_parse_mem(q, mb):
    assert parse_mem_mb(q) == mb
