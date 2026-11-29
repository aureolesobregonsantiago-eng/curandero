# Changelog

## 0.1.0 (unreleased)

- Closed-loop engine: detect → diagnose → guard → snapshot → act → verify → undo/re-plan → receipt
- Runtimes: Docker (CLI), Kubernetes (kubectl), deterministic simulator
- Rule-based diagnosis plus optional LLM providers (OpenAI-compatible, Anthropic, Ollama) with validation, clamping, redaction and fallback
- Policy guard: allow-list, risk ceiling, protected targets, caps, hourly budget, flapping detection
- Hash-chained receipt ledger, trust stats, Markdown postmortems
- `curandero simulate` policy testing with 7 bundled ground-truth scenarios
- Docker Compose live demo and least-privilege Kubernetes manifests
