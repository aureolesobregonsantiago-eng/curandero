#!/usr/bin/env bash
# Inject a failure into the demo API. Usage: ./break.sh [hang|leak|crash]
set -euo pipefail
mode="${1:-hang}"
case "$mode" in
  hang|leak|crash) curl -fsS "http://localhost:8000/chaos/$mode" ;;
  *) echo "usage: $0 [hang|leak|crash]" >&2; exit 1 ;;
esac
echo "Injected '$mode'. Watch the agent heal it:  docker compose logs -f curandero"
