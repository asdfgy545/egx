"""Read executable EGX quote cache files for dry-run breakout watching."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from .breakout_models import LiveQuote


@dataclass(frozen=True)
class QuoteCacheInfo:
    """Parsed quote cache plus non-secret cache diagnostics."""

    path: str
    source: str
    mtime: str | None
    age_seconds: float | None
    quote_count: int | None
    last_error: str | None
    schema_detected: str
    warnings: list[str]
    quotes: dict[str, LiveQuote]

    @property
    def quotes_loaded_count(self) -> int:
        return len(self.quotes)

    def report_metadata(self) -> dict[str, Any]:
        return {
            "path": self.path,
            "source": self.source,
            "mtime": self.mtime,
            "age_seconds": self.age_seconds,
            "quote_count": self.quote_count,
            "last_error": self.last_error,
            "quotes_loaded_count": self.quotes_loaded_count,
            "schema_detected": self.schema_detected,
            "warnings": list(self.warnings),
        }


def _parse_time(value: Any) -> datetime:
    if isinstance(value, datetime):
        dt = value
    elif isinstance(value, (int, float)):
        dt = datetime.fromtimestamp(float(value), tz=timezone.utc)
    elif isinstance(value, str) and value.strip():
        raw = value.strip()
        if raw.endswith("Z"):
            raw = raw[:-1] + "+00:00"
        dt = datetime.fromisoformat(raw)
    else:
        dt = datetime.now(timezone.utc)

    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def _as_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        if isinstance(value, str):
            value = value.replace(",", "").strip()
        return float(value)
    except (TypeError, ValueError):
        return None


def _as_int(value: Any) -> int | None:
    as_float = _as_float(value)
    if as_float is None:
        return None
    return int(as_float)


def _file_mtime(path: Path) -> datetime | None:
    try:
        return datetime.fromtimestamp(path.stat().st_mtime, tz=timezone.utc)
    except OSError:
        return None


def _merge_nested_quote(row: dict[str, Any]) -> dict[str, Any]:
    merged = dict(row)
    for key in ("quote", "record", "last_quote", "latest", "data", "item"):
        value = merged.get(key)
        if isinstance(value, dict):
            nested = dict(value)
            nested.update({k: v for k, v in merged.items() if k not in nested and k != key})
            return nested
    return merged


def _rows_from_value(value: Any, schema: str) -> tuple[list[dict[str, Any]], str] | None:
    if isinstance(value, list):
        return [_merge_nested_quote(row) for row in value if isinstance(row, dict)], schema
    if isinstance(value, dict):
        for nested_key in ("quotes", "data", "items", "rows", "prices", "records", "live_quotes"):
            nested = value.get(nested_key)
            if isinstance(nested, (list, dict)):
                return _rows_from_value(nested, f"{schema}.{nested_key}")
        rows = []
        for symbol, row in value.items():
            if isinstance(row, dict):
                merged = {"symbol": symbol, **row}
                rows.append(_merge_nested_quote(merged))
        return rows, schema
    return None


def _quote_rows(payload: Any) -> tuple[list[dict[str, Any]], str, str]:
    source = "cache"
    if isinstance(payload, list):
        return [_merge_nested_quote(row) for row in payload if isinstance(row, dict)], source, "list"
    if not isinstance(payload, dict):
        return [], source, "unsupported"

    source = str(payload.get("source") or source)
    for key in ("quotes", "data", "items", "rows", "prices", "records", "live_quotes"):
        value = payload.get(key)
        found = _rows_from_value(value, key)
        if found is not None:
            rows, schema = found
            return rows, source, schema

    # Some caches are a direct symbol -> quote mapping.
    rows = []
    for symbol, row in payload.items():
        if isinstance(row, dict):
            merged = {"symbol": symbol, **row}
            rows.append(_merge_nested_quote(merged))
    return rows, source, "symbol_map"


def inspect_quote_cache(path: str | Path, *, now: datetime | None = None) -> QuoteCacheInfo:
    """Read a local quote JSON cache and return quotes plus diagnostics."""
    cache_path = Path(path)
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    mtime_dt = _file_mtime(cache_path)
    mtime = mtime_dt.isoformat() if mtime_dt is not None else None
    age_seconds = round(max(0.0, (now - mtime_dt).total_seconds()), 2) if mtime_dt is not None else None

    if not cache_path.exists():
        return QuoteCacheInfo(
            path=str(cache_path),
            source="cache",
            mtime=None,
            age_seconds=None,
            quote_count=None,
            last_error=None,
            schema_detected="missing_file",
            warnings=["quote cache file missing"],
            quotes={},
        )

    try:
        payload = json.loads(cache_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError, UnicodeDecodeError):
        return QuoteCacheInfo(
            path=str(cache_path),
            source="cache",
            mtime=mtime,
            age_seconds=age_seconds,
            quote_count=None,
            last_error=None,
            schema_detected="unreadable",
            warnings=["quote cache unreadable"],
            quotes={},
        )

    rows, default_source, schema_detected = _quote_rows(payload)
    quote_count = _as_int(payload.get("quote_count")) if isinstance(payload, dict) else None
    last_error = None
    if isinstance(payload, dict) and payload.get("last_error") is not None:
        last_error = str(payload.get("last_error"))
    quotes: dict[str, LiveQuote] = {}
    for row in rows:
        symbol = str(row.get("symbol") or row.get("ticker") or row.get("code") or "").strip().upper()
        price = _as_float(
            row.get("price")
            or row.get("last")
            or row.get("close")
            or row.get("last_price")
            or row.get("current_price")
        )
        if not symbol or price is None or price <= 0:
            continue
        volume = _as_float(row.get("volume") or row.get("vol") or row.get("traded_volume"))
        timestamp = (
            row.get("timestamp")
            or row.get("quote_time")
            or row.get("updated_at")
            or row.get("last_update")
            or row.get("ts")
            or row.get("time")
        )
        quote_time = _parse_time(timestamp) if timestamp is not None else (mtime_dt or now)
        source = str(row.get("source") or default_source)
        quotes[symbol] = LiveQuote(
            symbol=symbol,
            price=price,
            volume=volume,
            quote_time=quote_time,
            source=source,
            open=_as_float(row.get("open") or row.get("open_price")),
            high=_as_float(row.get("high") or row.get("day_high")),
            low=_as_float(row.get("low") or row.get("day_low")),
            change_pct=_as_float(row.get("change_pct") or row.get("change_percent") or row.get("pct_change")),
        )

    warnings = []
    if last_error:
        warnings.append("quote cache last_error present")
    if quote_count is not None and quote_count != len(quotes):
        warnings.append("quote_count differs from loaded quotes")
    if not quotes:
        warnings.append("no quotes loaded")

    return QuoteCacheInfo(
        path=str(cache_path),
        source=default_source,
        mtime=mtime,
        age_seconds=age_seconds,
        quote_count=quote_count,
        last_error=last_error,
        schema_detected=schema_detected,
        warnings=warnings,
        quotes=quotes,
    )


def read_quote_cache(path: str | Path) -> dict[str, LiveQuote]:
    """Read a local quote JSON cache into `LiveQuote` objects.

    Missing or malformed files return an empty map. This function does not
    fetch network data and does not mutate the cache.
    """
    return inspect_quote_cache(path).quotes
