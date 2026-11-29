"""Append-only, hash-chained JSONL ledger of remediation receipts.

Every receipt embeds the hash of the previous one, so any edit or deletion
breaks the chain and `curandero ledger verify` catches it.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Any

from curandero.models import Receipt

GENESIS = "0" * 64


def _digest(prev: str, body: dict[str, Any]) -> str:
    canon = json.dumps(body, sort_keys=True, separators=(",", ":"), default=str)
    return hashlib.sha256((prev + canon).encode()).hexdigest()


class Ledger:
    def __init__(self, path: str | Path | None):
        self.path = Path(path) if path else None
        self._memory: list[dict[str, Any]] = []

    def entries(self) -> list[dict[str, Any]]:
        if self.path is None:
            return list(self._memory)
        if not self.path.exists():
            return []
        return [json.loads(line) for line in self.path.read_text().splitlines() if line.strip()]

    def append(self, receipt: Receipt) -> Receipt:
        entries = self.entries()
        receipt.prev_hash = entries[-1]["hash"] if entries else GENESIS
        body = receipt.to_dict()
        body.pop("hash", None)
        receipt.hash = _digest(receipt.prev_hash, body)
        record = receipt.to_dict()
        if self.path is None:
            self._memory.append(record)
        else:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            with self.path.open("a") as fh:
                fh.write(json.dumps(record, default=str) + "\n")
        return receipt

    def verify(self) -> tuple[bool, str]:
        prev = GENESIS
        for i, entry in enumerate(self.entries()):
            body = dict(entry)
            stored = body.pop("hash", "")
            if body.get("prev_hash") != prev:
                return False, f"entry {i}: chain broken (prev_hash mismatch)"
            if _digest(prev, body) != stored:
                return False, f"entry {i}: content was modified"
            prev = stored
        return True, f"{len(self.entries())} receipts, chain intact"

    def trust(self) -> dict[str, dict[str, float]]:
        """Track record per action type: how often it was applied and verified."""
        stats: dict[str, dict[str, float]] = {}
        for entry in self.entries():
            for att in entry.get("attempts", []):
                if not att.get("applied"):
                    continue
                name = att["hypothesis"]["action"]["name"]
                s = stats.setdefault(name, {"applied": 0, "verified": 0})
                s["applied"] += 1
                s["verified"] += 1 if att.get("verified") else 0
        for s in stats.values():
            s["success_rate"] = round(s["verified"] / s["applied"], 3) if s["applied"] else 0.0
        return stats
