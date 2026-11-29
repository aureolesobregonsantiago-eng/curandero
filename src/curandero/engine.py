"""The control loop: observe -> detect -> diagnose -> guard -> act -> verify -> (rollback | done) -> receipt."""

from __future__ import annotations

from collections.abc import Callable

from curandero.config import Config
from curandero.detect import Detector
from curandero.diagnosis import Diagnoser, build_diagnoser
from curandero.ledger import Ledger
from curandero.models import Attempt, Incident, Outcome, Receipt, Signal
from curandero.policy import Policy
from curandero.probes import PrometheusObserver
from curandero.runtimes.base import Runtime, RuntimeError_
from curandero.verify import verify

Emit = Callable[[str, str], None]


class Engine:
    def __init__(
        self, cfg: Config, runtime: Runtime, diagnoser: Diagnoser | None = None, ledger: Ledger | None = None, emit: Emit | None = None
    ):
        self.cfg = cfg
        self.runtime = runtime
        self.detector = Detector(cfg.slo)
        self.diagnoser = diagnoser or build_diagnoser(cfg)
        self.policy = Policy(cfg.policy)
        self.ledger = ledger or Ledger(cfg.agent.ledger)
        self.prometheus = PrometheusObserver(cfg.prometheus)
        self.emit = emit or (lambda phase, msg: None)
        # Incidents handed to a human stay open (and quiet) until the target is healthy again.
        self.open: dict[str, str] = {}

    # -- observation -----------------------------------------------------
    def observe(self, target: str) -> list[Signal]:
        return self.runtime.observe(target) + self.prometheus.observe(target)

    def tick(self) -> list[Receipt]:
        receipts = []
        for target in self.runtime.targets():
            try:
                incident = self.detector.detect(target, self.observe(target))
            except RuntimeError_ as exc:
                self.emit("warn", f"cannot observe {target}: {exc}")
                continue
            if incident is None:
                if self.open.pop(target, None):
                    self.emit("resolve", f"{target} is healthy again; closing the open incident")
                continue
            if self.open.get(target) == incident.kind:
                continue  # already escalated; do not spam or retry every tick
            receipt = self.handle(incident)
            receipts.append(receipt)
            if receipt.outcome is Outcome.HEALED:
                self.open.pop(target, None)
            else:
                self.open[target] = incident.kind
        return receipts

    def run(self, max_ticks: int | None = None) -> None:
        n = 0
        while max_ticks is None or n < max_ticks:
            self.tick()
            n += 1
            self.runtime.wait(self.cfg.agent.interval_seconds)

    # -- remediation -----------------------------------------------------
    def handle(self, incident: Incident) -> Receipt:
        rt, cfg = self.runtime, self.cfg
        started = rt.now()
        t = incident.target
        self.emit("detect", f"{incident.kind} on {t} ({incident.severity}) [{incident.id}]")
        attempts: list[Attempt] = []
        engine_name = "none"

        def done(outcome: Outcome) -> Receipt:
            r = Receipt(incident, engine_name, attempts, outcome, started, rt.now())
            self.ledger.append(r)
            self.emit("receipt", f"{outcome.value.upper()} {t} in {len(attempts)} step(s) - receipt {r.hash[:12]}")
            return r

        if cfg.agent.mode == "observe":
            return done(Outcome.SUGGESTED)

        if self.policy.is_flapping(t, rt.now()):
            self.emit("guard", f"{t} failed again within cooldown; refusing to paper over it")
            return done(Outcome.ESCALATED)

        try:
            facts = rt.snapshot(t)
        except RuntimeError_:
            facts = {}
        tried: set[str] = set()
        applied = 0
        for _ in range(10):  # hard bound on planning iterations
            if applied >= cfg.policy.max_attempts_per_incident:
                break
            diagnosis = self.diagnoser.diagnose(incident, facts, attempts)
            engine_name = diagnosis.engine
            hyp = next((h for h in diagnosis.hypotheses if h.action.key() not in tried), None)
            if hyp is None:
                break
            tried.add(hyp.action.key())
            act = hyp.action
            self.emit("diagnose", f"[{engine_name}] {hyp.cause} (p={hyp.confidence:.2f}) -> {act.key()}")

            if cfg.agent.mode == "suggest":
                attempts.append(Attempt(hyp, "suggest-only", detail=hyp.rationale))
                continue
            if not rt.supports(act.name):
                attempts.append(Attempt(hyp, f"blocked:{rt.name} runtime cannot {act.name}"))
                self.emit("guard", f"skip {act.name}: not supported by {rt.name} runtime")
                continue
            decision = self.policy.evaluate(act, rt.now())
            if not decision.allowed:
                attempts.append(Attempt(hyp, f"blocked:{decision.reason}"))
                self.emit("guard", f"blocked {act.key()}: {decision.reason}")
                continue
            if act.name == "escalate":
                attempts.append(Attempt(hyp, "allowed", detail=hyp.rationale))
                self.emit("escalate", f"{t}: {hyp.rationale}")
                return done(Outcome.ESCALATED)

            t0 = rt.now()
            snap = rt.snapshot(t)
            att = Attempt(hyp, "allowed")
            attempts.append(att)
            try:
                att.detail = rt.apply(act)
                att.applied = True
                applied += 1
                self.policy.record_action(rt.now())
                self.emit("act", att.detail)
            except RuntimeError_ as exc:
                att.detail = f"apply failed: {exc}"
                self.emit("warn", att.detail)
                continue
            verdict = verify(self.observe, rt, self.detector, t, cfg.verify)
            att.verified = verdict.ok
            att.duration_s = round(rt.now() - t0, 2)
            if verdict.ok:
                att.detail += f"; verified: {verdict.detail}"
                self.emit("verify", f"PASS {verdict.detail}")
                self.policy.record_healed(t, rt.now())
                return done(Outcome.HEALED)
            self.emit("verify", f"FAIL {verdict.detail}")
            try:
                undo = rt.restore(t, snap, act)
                att.rolled_back = True
                att.detail += f"; rolled back: {undo}"
                self.emit("rollback", undo)
            except RuntimeError_ as exc:
                att.detail += f"; ROLLBACK FAILED: {exc}"
                self.emit("warn", f"rollback failed: {exc}")
                return done(Outcome.FAILED)
            facts = {**facts, **rt.snapshot(t)}

        if cfg.agent.mode == "suggest" and attempts:
            return done(Outcome.SUGGESTED)
        if any(a.applied for a in attempts):
            self.emit("escalate", f"{t}: attempts exhausted, all changes rolled back")
            return done(Outcome.FAILED)
        if attempts and all(a.decision.startswith("blocked") for a in attempts):
            return done(Outcome.BLOCKED)
        return done(Outcome.ESCALATED)
