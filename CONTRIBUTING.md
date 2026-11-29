# Contributing to Curandero

Thanks for helping make self-healing infrastructure trustworthy.

## Setup

```bash
git clone https://github.com/aureolesobregonsantiago-eng/curandero && cd curandero
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
pytest && ruff check . && ruff format --check . && curandero demo
```

No Docker or cluster is needed for the test suite. Runtimes are tested through injected command runners and a stateful fake `docker` binary (`tests/fakes/docker`).

## Ground rules

1. **Zero runtime dependencies.** The agent must stay a single `pip install` on Python 3.11+. Dev-only tools are fine.
2. **Every new action must be reversible.** Implement `snapshot` / `_apply` / `restore` in each runtime that supports it, give it a fixed risk score in `models.ACTION_RISK`, and add policy limits if it takes parameters.
3. **Every new behavior needs a scenario.** If you teach the agent a new failure mode, add a TOML file under `src/curandero/scenarios/` with a ground-truth cure and an `[expect]` block. Scenarios showing when the agent must *not* act are just as valuable.
4. **The LLM never gets new powers.** LLM output goes through `parse_hypotheses` validation and the policy guard. PRs that let model output reach a shell or API directly will be declined.
5. Keep the core types in `models.py` free of I/O.

## Adding a runtime

Subclass `curandero.runtimes.base.Runtime`, declare `supported_actions`, implement `targets`, `observe`, `snapshot`, `_apply` and `restore`, accept an injectable command runner for tests, and register it in `runtimes/__init__.py::build_runtime`.

## Pull requests

- One topic per PR, with tests. CI runs lint, format, tests on Python 3.11 to 3.13, the scenario simulation and a live Docker smoke test.
- Use [Conventional Commits](https://www.conventionalcommits.org/) (`feat:`, `fix:`, `docs:`...).
- By contributing you agree your work is released under the MIT License.

## Code of conduct

Be kind, assume good faith, and keep discussions technical. Harassment of any kind is not tolerated.
