#!/usr/bin/env bash
# CI smoke test: start the demo, wedge the API, and require a verified heal in the ledger.
set -euo pipefail
cd "$(dirname "$0")"
mkdir -p ledger && chmod 777 ledger
docker compose up -d --build
trap 'docker compose logs curandero; docker compose down -v' EXIT
for _ in $(seq 30); do curl -fsS localhost:8000/healthz >/dev/null 2>&1 && break; sleep 1; done
./break.sh hang
for _ in $(seq 60); do
  if grep -q '"outcome": "healed"' ledger/ledger.jsonl 2>/dev/null; then
    echo "healed and verified"; curl -fsS -m 3 localhost:8000/healthz; exit 0
  fi
  sleep 2
done
echo "agent did not heal the service in time" >&2
exit 1
