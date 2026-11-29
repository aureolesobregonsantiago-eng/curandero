"""curandero command line."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tomllib
from pathlib import Path

from curandero import __version__
from curandero import config as config_mod
from curandero.ledger import Ledger
from curandero.report import postmortem

COLORS = {
    "detect": "\033[1;31m",
    "diagnose": "\033[36m",
    "guard": "\033[33m",
    "act": "\033[1;34m",
    "verify": "\033[32m",
    "rollback": "\033[35m",
    "escalate": "\033[1;33m",
    "receipt": "\033[1;37m",
    "resolve": "\033[32m",
    "warn": "\033[31m",
    "ok": "\033[1;32m",
    "fail": "\033[1;31m",
}
RESET = "\033[0m"


def _color() -> bool:
    return sys.stdout.isatty() and not os.environ.get("NO_COLOR")


def paint(phase: str, text: str) -> str:
    return f"{COLORS.get(phase, '')}{text}{RESET}" if _color() else text


def printer(phase: str, msg: str) -> None:
    print(f"  {paint(phase, f'{phase:>8}')}  {msg}", flush=True)


def _base_cfg(path: str | None) -> dict:
    if not path:
        return {}
    with open(path, "rb") as fh:
        return tomllib.load(fh)


def cmd_demo(args) -> int:
    from curandero.simulate import bundled_scenarios, load_scenario, run_scenario

    paths = [Path(p) for p in args.paths] if getattr(args, "paths", None) else bundled_scenarios()
    base = _base_cfg(args.config)
    results = []
    for p in paths:
        sc = load_scenario(p)
        if not args.quiet:
            print(f"\n{paint('receipt', '▶ ' + sc['name'])}")
            if sc.get("description"):
                print(f"  {' '.join(sc['description'].split())}")
        res = run_scenario(sc, base, emit=None if args.quiet else printer)
        results.append(res)
        if not args.quiet:
            for f in res.failures:
                printer("fail", f)
    passed = sum(r.passed for r in results)
    print("\n" + "─" * 64)
    for r in results:
        tag = paint("ok", "PASS") if r.passed else paint("fail", "FAIL")
        outcome = ",".join(x.outcome.value for x in r.receipts) or "-"
        print(f"  {tag}  {r.name:<52} {outcome}")
    print(f"\n  {passed}/{len(results)} scenarios passed")
    if args.json:
        Path(args.json).write_text(
            json.dumps(
                [
                    {"name": r.name, "passed": r.passed, "failures": r.failures, "receipts": [x.to_dict() for x in r.receipts]}
                    for r in results
                ],
                indent=2,
                default=str,
            )
        )
    return 0 if passed == len(results) else 1


def cmd_run(args) -> int:
    from curandero.engine import Engine
    from curandero.runtimes import build_runtime

    cfg = config_mod.load(args.config)
    if args.mode:
        cfg.agent.mode = args.mode
    runtime = build_runtime(cfg)
    engine = Engine(cfg, runtime, emit=printer)
    print(
        f"curandero {__version__}: runtime={runtime.name} mode={cfg.agent.mode} "
        f"diagnosis={cfg.llm.provider if cfg.llm.provider != 'none' else 'rules'} ledger={cfg.agent.ledger}"
    )
    try:
        engine.run(max_ticks=1 if args.once else args.ticks)
    except KeyboardInterrupt:
        print("\nstopped")
    return 0


def cmd_ledger(args) -> int:
    path = args.ledger or (config_mod.load(args.config).agent.ledger if args.config else ".curandero/ledger.jsonl")
    led = Ledger(path)
    if args.action == "verify":
        ok, msg = led.verify()
        print(paint("ok" if ok else "fail", ("OK " if ok else "TAMPERED ") + msg))
        return 0 if ok else 2
    if args.action == "trust":
        stats = led.trust()
        if not stats:
            print("no applied actions yet")
        for name, s in sorted(stats.items()):
            print(f"  {name:<20} applied={int(s['applied']):<4} verified={int(s['verified']):<4} success={s['success_rate']:.0%}")
        return 0
    for e in led.entries():
        inc = e["incident"]
        print(f"  {e['hash'][:12]}  {inc['id']}  {inc['kind']:<11} {inc['target']:<20} {e['outcome']}")
    return 0


def cmd_report(args) -> int:
    path = args.ledger or ".curandero/ledger.jsonl"
    for e in Ledger(path).entries():
        if e["incident"]["id"] == args.incident or e["hash"].startswith(args.incident):
            print(postmortem(e))
            return 0
    print(f"incident {args.incident} not found in {path}", file=sys.stderr)
    return 1


def cmd_doctor(args) -> int:
    cfg = config_mod.load(args.config)
    key_env = cfg.llm.api_key_env or ("ANTHROPIC_API_KEY" if cfg.llm.provider == "anthropic" else "OPENAI_API_KEY")
    runtime_bin = {"docker": "docker", "kubernetes": "kubectl"}.get(cfg.agent.runtime)
    checks = [
        ("python >= 3.11", sys.version_info >= (3, 11)),
        ("docker CLI", shutil.which("docker") is not None),
        ("kubectl", shutil.which("kubectl") is not None),
        (f"runtime '{cfg.agent.runtime}' usable", runtime_bin is None or shutil.which(runtime_bin) is not None),
        (f"llm provider '{cfg.llm.provider}'", cfg.llm.provider in ("none", "ollama") or bool(os.environ.get(key_env))),
    ]
    for name, ok in checks:
        print(f"  {paint('ok', 'ok  ') if ok else paint('warn', 'miss')}  {name}")
    return 0


EXAMPLE = Path(__file__).with_name("example.toml")


def cmd_init(args) -> int:
    dest = Path(args.path)
    if dest.exists() and not args.force:
        print(f"{dest} exists (use --force)", file=sys.stderr)
        return 1
    dest.write_text(EXAMPLE.read_text())
    print(f"wrote {dest}")
    return 0


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="curandero", description="The self-healing agent that proves every fix.")
    p.add_argument("--version", action="version", version=f"curandero {__version__}")
    sub = p.add_subparsers(dest="cmd", required=True)

    d = sub.add_parser("demo", help="run the bundled failure scenarios in the simulator (no Docker, no API key)")
    d.add_argument("-c", "--config")
    d.add_argument("-q", "--quiet", action="store_true")
    d.add_argument("--json", help="write results to this file")
    d.set_defaults(func=cmd_demo, paths=None)

    s = sub.add_parser("simulate", help="test YOUR policy against scenario files; non-zero exit on regression")
    s.add_argument("paths", nargs="+")
    s.add_argument("-c", "--config")
    s.add_argument("-q", "--quiet", action="store_true")
    s.add_argument("--json")
    s.set_defaults(func=cmd_demo)

    r = sub.add_parser("run", help="run the agent against Docker or Kubernetes")
    r.add_argument("-c", "--config", required=True)
    r.add_argument("--mode", choices=config_mod.MODES)
    r.add_argument("--once", action="store_true", help="single observe/heal pass")
    r.add_argument("--ticks", type=int, default=None)
    r.set_defaults(func=cmd_run)

    lg = sub.add_parser("ledger", help="inspect the tamper-evident receipt ledger")
    lg.add_argument("action", choices=["show", "verify", "trust"], nargs="?", default="show")
    lg.add_argument("--ledger")
    lg.add_argument("-c", "--config")
    lg.set_defaults(func=cmd_ledger)

    rp = sub.add_parser("report", help="print a Markdown postmortem for an incident")
    rp.add_argument("incident", help="incident id or receipt hash prefix")
    rp.add_argument("--ledger")
    rp.set_defaults(func=cmd_report)

    dr = sub.add_parser("doctor", help="check local prerequisites")
    dr.add_argument("-c", "--config")
    dr.set_defaults(func=cmd_doctor)

    it = sub.add_parser("init", help="write an example curandero.toml")
    it.add_argument("path", nargs="?", default="curandero.toml")
    it.add_argument("--force", action="store_true")
    it.set_defaults(func=cmd_init)
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        return args.func(args)
    except config_mod.ConfigError as exc:
        print(f"config error: {exc}", file=sys.stderr)
        return 2
    except FileNotFoundError as exc:
        print(f"file not found: {exc.filename}", file=sys.stderr)
        return 2
