"""Append-only JSONL store for dry-run breakout watcher decisions."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any


def _json_default(value: Any) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


class BreakoutStore:
    """Small JSONL state store with duplicate alert lookup."""

    def __init__(self, path: str | Path):
        self.path = Path(path)

    def append(self, record: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.path.open("a", encoding="utf-8") as f:
            f.write(json.dumps(record, ensure_ascii=False, default=_json_default, sort_keys=True))
            f.write("\n")

    def read_records(self) -> list[dict[str, Any]]:
        if not self.path.exists():
            return []
        records = []
        for line in self.path.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            try:
                value = json.loads(line)
            except json.JSONDecodeError:
                continue
            if isinstance(value, dict):
                records.append(value)
        return records

    def has_emitted(self, date: str, symbol: str, outcome: str) -> bool:
        symbol = symbol.strip().upper()
        return any(
            str(record.get("date")) == date
            and str(record.get("symbol", "")).upper() == symbol
            and str(record.get("outcome")) == outcome
            for record in self.read_records()
        )

    def latest_for(self, date: str, symbol: str) -> dict[str, Any] | None:
        symbol = symbol.strip().upper()
        for record in reversed(self.read_records()):
            if str(record.get("date")) == date and str(record.get("symbol", "")).upper() == symbol:
                return record
        return None
