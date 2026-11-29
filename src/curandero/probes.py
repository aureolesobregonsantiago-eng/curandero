"""Observability probes that are independent of the runtime (HTTP, Prometheus)."""

from __future__ import annotations

import json
import time
import urllib.parse
import urllib.request
from collections.abc import Callable

from curandero.config import PrometheusConfig
from curandero.models import Signal

Fetch = Callable[[str, float], tuple[int, bytes]]


def default_fetch(url: str, timeout: float) -> tuple[int, bytes]:
    if not url.startswith(("http://", "https://")):
        return 0, b""
    try:
        with urllib.request.urlopen(url, timeout=timeout) as resp:  # noqa: S310 (operator-configured URL)
            return resp.status, resp.read()
    except urllib.error.HTTPError as exc:
        return exc.code, b""
    except Exception:
        return 0, b""


def http_health(target: str, url: str, fetch: Fetch = default_fetch, timeout: float = 2.0) -> list[Signal]:
    start = time.monotonic()
    status, _ = fetch(url, timeout)
    elapsed_ms = (time.monotonic() - start) * 1000
    return [
        Signal(target, "health", 200 <= status < 300, source="http"),
        Signal(target, "probe_latency_ms", round(elapsed_ms, 1), source="http"),
    ]


class PrometheusObserver:
    """Turns PromQL instant queries into signals, e.g. p95 latency or error rate per target."""

    def __init__(self, cfg: PrometheusConfig, fetch: Fetch = default_fetch):
        self.cfg = cfg
        self.fetch = fetch

    def observe(self, target: str) -> list[Signal]:
        if not self.cfg.url:
            return []
        out: list[Signal] = []
        for q in self.cfg.queries:
            if q.target != target:
                continue
            url = self.cfg.url.rstrip("/") + "/api/v1/query?" + urllib.parse.urlencode({"query": q.query})
            status, body = self.fetch(url, 5.0)
            if status != 200:
                continue
            try:
                result = json.loads(body)["data"]["result"]
                if result:
                    out.append(Signal(target, q.kind, float(result[0]["value"][1]), source="prometheus"))
            except (KeyError, ValueError, IndexError, TypeError):
                continue
        return out
