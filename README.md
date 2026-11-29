<div align="center">

# 🌿 Curandero

**The self-healing agent that proves every fix.**

Detect → diagnose → act → **verify** → roll back if it didn't work → leave a tamper-evident receipt.
For Docker and Kubernetes. Runs with zero dependencies and no API key. Plug in an LLM if you want one.

[![CI](https://github.com/aureolesobregonsantiago-eng/curandero/actions/workflows/ci.yml/badge.svg)](https://github.com/aureolesobregonsantiago-eng/curandero/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/badge/pypi-coming%20soon-lightgrey)](#)
[![Python](https://img.shields.io/badge/python-3.11%2B-blue)](#)
[![License: MIT](https://img.shields.io/badge/license-MIT-green)](LICENSE)
[![Dependencies](https://img.shields.io/badge/runtime%20deps-0-brightgreen)](pyproject.toml)

<!-- Rendered from `curandero demo` output. Swap for a live Docker recording (vhs/asciinema) when available. -->
<img src="docs/demo.gif" alt="curandero demo: an agent detects a crash loop, tries a restart, verification fails, it undoes it and rolls back the deploy" width="760">

</div>

---

Most "AI for ops" tools stop at **explaining** what broke. The few that act usually trust the action itself: *restart issued, done.*
Curandero treats every remediation like a transaction:

1. **Snapshot** what it's about to touch.
2. **Act** with the smallest change that could work.
3. **Verify** against your SLOs for *N* consecutive checks. "The command succeeded" is not proof.
4. **Undo** automatically if verification fails, then **re-plan** using that failure as evidence.
5. **Record** a hash-chained receipt and a ready-to-paste postmortem.

And before any of that touches production, you can **test your remediation policy offline** in CI, against failure scenarios with a known correct answer.

```text
$ curandero demo
▶ Bad deploy with ambiguous logs (self-correction)
    detect  crash_loop on payments (critical) [inc-0032d463]
  diagnose  [rules] transient crash (p=0.55) -> restart()
       act  restarted payments
    verify  FAIL still failing after 12 checks: crash_loop, unhealthy
  rollback  restart left no persistent change on payments; nothing to undo
  diagnose  [rules] regression in latest revision (p=0.45) -> rollback()
       act  rolled payments back to revision 1
    verify  PASS healthy for 3 consecutive checks
   receipt  HEALED payments in 2 step(s) - receipt ed9bf243435f

▶ Upstream database is down (knowing when NOT to act)
    detect  unhealthy on orders (high) [inc-5ad7b0fa]
  diagnose  [rules] upstream dependency unavailable (p=0.85) -> escalate()
  escalate  orders: logs show the dependency refusing connections; restarting this service cannot fix it
```

Full output: [`docs/demo-output.txt`](docs/demo-output.txt). Example generated postmortem: [`docs/example-postmortem.md`](docs/example-postmortem.md).

## Quickstart

### 1. Thirty seconds, no Docker, no API key

```bash
pip install git+https://github.com/aureolesobregonsantiago-eng/curandero
curandero demo
```

This runs 7 failure scenarios (hung worker, OOM kill, bad deploy, traffic spike, dependency outage, protected database, fix over budget) in the built-in simulator and checks that the agent picked the right fix **or correctly refused to act**.

### 2. Live self-healing with Docker

```bash
git clone https://github.com/aureolesobregonsantiago-eng/curandero && cd curandero/demo
docker compose up --build -d
./break.sh hang          # or: leak (OOM kill) | crash (exit 1)
docker compose logs -f curandero
```

The compose file starts a deliberately breakable API (64 MiB limit, no Docker restart policy) and the agent. `hang` wedges the worker pool so `/healthz` times out → the agent restarts the container and verifies. `leak` gets the container OOM-killed → the agent raises the memory limit within policy and verifies. Every outcome lands in `demo/ledger/ledger.jsonl`:

```bash
docker compose run --rm curandero ledger verify --ledger /data/ledger.jsonl
docker compose run --rm curandero report <incident-id> --ledger /data/ledger.jsonl
```

### 3. Kubernetes

```bash
kubectl apply -f deploy/kubernetes/curandero.yaml   # least-privilege Role, starts in suggest mode
kubectl apply -f deploy/kubernetes/sample-app.yaml  # a Deployment labelled curandero.io/enabled=true
kubectl set image deployment/hello hello=nginx:does-not-exist   # break it
kubectl logs -f deploy/curandero
```

Or from your laptop with your own kubeconfig: `curandero init`, set `runtime = "kubernetes"`, then `curandero run -c curandero.toml`.

## Proven, not just tested

Besides the unit and scenario suite (53 tests, no network needed), every path below was run live before release:

| Environment | Failure injected | What Curandero did |
|---|---|---|
| Docker Compose demo | `./break.sh hang` (health checks time out) | restart → 3/3 healthy checks → HEALED |
| Docker Compose demo | `./break.sh leak` (OOMKilled at 64 MiB) | `docker update --memory 256m` + restart → HEALED |
| Docker Compose demo | `./break.sh crash` twice within the cooldown | 1st: restart → HEALED. 2nd: refused to loop → ESCALATED once, closed itself when the service came back |
| kind (Kubernetes 1.31), agent on a laptop | `kubectl set image ... nginx:does-not-exist` | `kubectl rollout undo` → HEALED |
| kind, agent **in-cluster** with the shipped least-privilege Role | same | `rollout undo` → HEALED |

## How it works

```mermaid
flowchart LR
    subgraph Observe
      R[Runtime state<br/>Docker / K8s] --> S((Signals))
      P[HTTP probes] --> S
      M[Prometheus<br/>PromQL] --> S
      L[Logs] --> S
    end
    S --> D{Detector<br/>SLO rules}
    D -- incident --> F{Flapping?}
    F -- yes --> E[Escalate]
    F -- no --> DX[Diagnoser<br/>rules or LLM]
    DX -- ranked hypotheses<br/>catalog actions only --> G{Policy guard<br/>risk · blast radius ·<br/>protected · limits}
    G -- blocked --> DX
    G -- escalate --> E
    G -- allowed --> SN[Snapshot] --> A[Act] --> V{Verify<br/>N healthy checks}
    V -- pass --> H[Healed]
    V -- fail --> U[Undo from snapshot] -- failure as context --> DX
    H --> RC[(Hash-chained<br/>receipt ledger)]
    E --> RC
    U -. attempts exhausted .-> RC
    RC --> PM[Postmortem · trust stats]
```

| Layer | Module | Responsibility |
|---|---|---|
| Runtimes | `runtimes/docker.py`, `runtimes/kubernetes.py`, `runtimes/sim.py` | The **only** code that touches infrastructure. Observe, snapshot, apply, restore. |
| Probes | `probes.py` | HTTP health and Prometheus instant queries → signals. |
| Detection | `detect.py` | Signals → one prioritized incident per target (OOM > crash loop > bad image > unhealthy > SLO breach). |
| Diagnosis | `diagnosis/rules.py`, `diagnosis/llm.py` | Incident + failed attempts → ranked hypotheses, each bound to **one catalog action**. |
| Guardrails | `policy.py` | Allow-list, risk ceiling, protected targets, replica and memory caps, hourly action budget, flapping detection. |
| Verification | `verify.py` | Consecutive-healthy-checks rule with timeout. |
| Evidence | `ledger.py`, `report.py` | Append-only SHA-256 chain, trust stats per action, Markdown postmortems. |
| Simulation | `simulate.py`, `scenarios/*.toml` | Ground-truth failure scenarios to test policies offline. |

### The LLM never holds the keys

With `llm.provider` set (`openai` covers any OpenAI-compatible API such as OpenAI, xAI, Groq, vLLM or LM Studio; also `anthropic` and `ollama`), the model only **ranks hypotheses**. Its output is:

- parsed as JSON and **schema-validated**; unknown actions are dropped, parameters are **clamped** to policy limits,
- passed through the same policy guard, snapshot, verification and undo as rule-based plans,
- built from **redacted** evidence (IPs, emails, bearer tokens, `password=`-style secrets and long random strings are scrubbed before anything leaves the machine),
- **optional**: on timeout, auth error or garbage output, Curandero falls back to the rule engine and records that in the receipt (`llm:openai+rules-fallback`).

```toml
[llm]
provider = "openai"
model = "gpt-4o-mini"
api_key_env = "OPENAI_API_KEY"   # the env var NAME, never the key
```

## Test your remediation policy like code

```bash
curandero simulate examples/*.toml -c curandero.toml
```

A scenario declares services, injects faults with a **known cure**, and states what a correct agent must do:

```toml
name = "Checkout must never be rolled back automatically"

[config.policy]
allowed_actions = ["restart", "scale", "raise_memory_limit", "escalate"]

[[services]]
name = "checkout"

[[faults]]
service = "checkout"
type = "bad_deploy"        # hang | oom | bad_deploy | overload | dependency_down

[expect]
outcome = "failed"         # healed | escalated | blocked | failed | suggested
max_applied = 1
final_state = { revision = 2 }
```

The simulator checks the agent's claim against ground truth: "healed" must really be healthy, and every failed attempt must leave the system exactly where it was. Policy regressions fail your CI before they reach a cluster.

## Configuration

`curandero init` writes a fully commented [`curandero.toml`](src/curandero/example.toml). The essentials:

| Key | Default | Meaning |
|---|---|---|
| `agent.mode` | `auto` | `observe` (detect only), `suggest` (plan, never act), `auto` |
| `policy.max_risk` | `3` | restart=1, scale=2, raise_memory_limit=2, rollback=3 |
| `policy.max_actions_per_hour` | `10` | global blast-radius budget |
| `policy.cooldown_seconds` | `60` | target breaks again inside this window → escalate instead of looping |
| `policy.protected` | `[]` | targets the agent may diagnose but never touch |
| `verify.checks` | `3` | consecutive healthy observations before a fix counts |
| `slo.latency_p95_ms` / `slo.error_rate` | `500` / `0.05` | SLO thresholds (feed them from Prometheus) |

Opt-in is explicit everywhere: Docker containers need the label `curandero.enable=true` (optionally `curandero.health-url`), and Kubernetes Deployments need `curandero.io/enabled=true`.

## CLI

```text
curandero demo                         run the bundled scenarios (simulator)
curandero simulate PATH... [-c cfg]    test your policy against scenario files
curandero run -c cfg [--once] [--mode suggest]
curandero ledger [show|verify|trust]   inspect the receipt chain and per-action success rates
curandero report INCIDENT_ID           Markdown postmortem
curandero doctor | init
```

## How this differs

Curandero is built to sit next to these projects, not to replace them. Comparison based on their public docs as of November 2026; corrections welcome.

| | Main job | Acts on its own? | Checks that the fix worked, undoes it if not | Policy simulation offline | Tamper-evident audit | Runs with no LLM |
|---|---|---|---|---|---|---|
| [**K8sGPT**](https://github.com/k8sgpt-ai/k8sgpt) | Scan clusters, explain issues in plain English | Opt-in alpha operator mode, focused on image failures | Partly (dry-run and safety gate before applying) | No | CRD status | Analyzers yes, explanations need an AI backend |
| [**HolmesGPT**](https://github.com/HolmesGPT/holmesgpt) | Root-cause investigation agent (CNCF sandbox) | Every change needs human approval (remediation MCP) | No, a human approves | No | No | No |
| [**Robusta**](https://github.com/robusta-dev/robusta) | Alert enrichment, routing, YAML playbooks | Yes, with static playbooks | No built-in check-and-undo | No | No | Yes (AI via HolmesGPT, a paid feature) |
| [**Keep**](https://github.com/keephq/keep) | AIOps alert management and workflows | Through workflows you write | No | No | No | Yes |
| **Curandero** | **Closed-loop remediation with proof** | **Yes, within policy, with self-correction** | **Yes: N healthy checks, automatic undo, re-plans** | **Yes (`simulate`)** | **Yes (SHA-256 chain)** | **Yes (rules first, LLM optional)** |

Curandero also runs on plain **Docker** hosts, not only Kubernetes, and has **zero runtime dependencies**: a single `pip install`, Python 3.11+ standard library only.

## Safety model

- Opt-in per workload. Nothing unlabelled is ever touched.
- Fixed action catalog with fixed risk scores. No arbitrary shell or kubectl.
- Every state-changing action is snapshotted and reversible; restores are recorded.
- `suggest` mode for adoption: run it for a week, read the receipts, then turn on `auto`.
- The Kubernetes manifest uses a namespace-scoped Role with only the verbs the actions need.
- The Docker demo mounts the Docker socket, which is root-equivalent on that host. Use it for demos and single-host setups you control.

Report vulnerabilities privately; see [SECURITY.md](SECURITY.md).

## Roadmap

- [ ] Prometheus Alertmanager webhook as an incident source
- [ ] Slack/Teams approval buttons for `suggest` mode
- [ ] Trust-gated autonomy: an action type graduates to `auto` only after N verified successes in your environment
- [ ] More actions: cordon/drain node, HPA bounds, feature-flag kill switch
- [ ] Record & replay: turn real incidents from the ledger into simulation scenarios automatically
- [ ] Helm chart and PyPI release

## Curandero Cloud (early access)

Running Curandero for a team? A hosted control plane is in the works: fleet-wide receipt search, approval flows, trust scores across clusters, and SOC 2-friendly audit exports. The open-source agent stays MIT and fully functional on its own.
👉 **[Join the early-access list](https://github.com/aureolesobregonsantiago-eng/curandero/discussions)** <!-- TODO: replace with a waitlist form -->

## Contributing

PRs are welcome, especially new runtimes, actions and failure scenarios. See [CONTRIBUTING.md](CONTRIBUTING.md).

## Author

🇲🇽 [Léelo en español](README.es.md)

Built by **Santiago Aureoles Obregón** (Mexico City), who works on autonomous AI agents and self-healing infrastructure.
[GitHub](https://github.com/aureolesobregonsantiago-eng) · [LinkedIn](#) <!-- TODO -->

Licensed under the [MIT License](LICENSE).
