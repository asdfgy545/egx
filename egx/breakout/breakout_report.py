"""Dry-run breakout watcher report generation."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path
from typing import Any


def _iso(value: datetime | str) -> str:
    if isinstance(value, datetime):
        return value.isoformat()
    return str(value)


def _candidate_summary(decision: dict[str, Any]) -> dict[str, Any]:
    summary = {
        "symbol": str(decision.get("symbol", "")).upper(),
        "score": float(decision.get("score") or 0.0),
        "outcome": str(decision.get("outcome") or ""),
    }
    for key in (
        "price",
        "breakout",
        "entry_high",
        "t1",
        "t2",
        "sl",
        "source",
        "reason",
        "volume_ratio",
        "volume_status",
        "relative_strength",
        "relative_strength_source",
        "macro_support",
        "macro_support_source",
        "fakeout_risk",
        "fakeout_risk_source",
        "live_phase",
        "minutes_since_open",
        "base_score",
        "score_modifier_total",
        "sector",
        "sector_trend_status",
        "sector_live_strength_score",
        "sector_momentum_rank",
        "sector_candidates_count",
        "sector_breakout_count",
        "sector_pre_breakout_count",
        "sector_avg_change_pct",
        "sector_volume_confirmation_rate",
        "is_sector_leader",
        "sector_relative_strength_rank",
        "stock_vs_sector_strength",
        "orb_position",
        "vwap_status",
        "adx_status",
        "ema_alignment",
        "squeeze_status",
        "fakeout_risk_score",
        "opening_gap_risk",
        "reason_codes",
    ):
        if key in decision:
            summary[key] = decision[key]
    return summary


def _count_by(decisions: list[dict[str, Any]], key: str, default: str = "UNKNOWN") -> dict[str, int]:
    counts: dict[str, int] = {}
    for decision in decisions:
        value = str(decision.get(key) if decision.get(key) not in (None, "") else default)
        counts[value] = counts.get(value, 0) + 1
    return counts


def _breakout_by_phase(decisions: list[dict[str, Any]]) -> dict[str, int]:
    counts: dict[str, int] = {}
    for decision in decisions:
        if str(decision.get("outcome")) != "BREAKOUT_CONFIRMED":
            continue
        phase = str(decision.get("live_phase") or "UNKNOWN")
        counts[phase] = counts.get(phase, 0) + 1
    return counts


def _sector_summary(decisions: list[dict[str, Any]]) -> dict[str, Any]:
    sectors: dict[str, dict[str, Any]] = {}
    for decision in decisions:
        sector = str(decision.get("sector") or "UNKNOWN")
        item = sectors.setdefault(
            sector,
            {
                "sector": sector,
                "trend_status": str(decision.get("sector_trend_status") or "UNKNOWN"),
                "candidates_count": int(decision.get("sector_candidates_count") or 0),
                "breakout_count": int(decision.get("sector_breakout_count") or 0),
                "pre_breakout_count": int(decision.get("sector_pre_breakout_count") or 0),
                "avg_change_pct": float(decision.get("sector_avg_change_pct") or 0.0),
                "volume_confirmation_rate": float(decision.get("sector_volume_confirmation_rate") or 0.0),
                "leaders": [],
            },
        )
        if decision.get("is_sector_leader"):
            item["leaders"].append(str(decision.get("symbol", "")).upper())
    return sectors


def build_report(
    *,
    run_date: str,
    generated_at: datetime | str,
    watchlist_count: int,
    quotes_count: int,
    decisions: list[dict[str, Any]],
    skipped: list[dict[str, Any]],
    max_candidates: int = 10,
    min_score: float = 0.0,
    quote_cache: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Build a secret-free JSON-serializable dry-run summary."""
    alert_counts: dict[str, int] = {}
    for decision in decisions:
        outcome = str(decision.get("outcome") or "UNKNOWN")
        alert_counts[outcome] = alert_counts.get(outcome, 0) + 1

    def top_for(outcome: str) -> list[dict[str, Any]]:
        matches = [
            decision
            for decision in decisions
            if str(decision.get("outcome")) == outcome and float(decision.get("score") or 0.0) >= min_score
        ]
        matches.sort(key=lambda item: float(item.get("score") or 0.0), reverse=True)
        return [_candidate_summary(item) for item in matches[:max_candidates]]

    top_candidates = [
        decision for decision in decisions if float(decision.get("score") or 0.0) >= min_score
    ]
    top_candidates.sort(key=lambda item: float(item.get("score") or 0.0), reverse=True)
    quote_cache = quote_cache or {}
    warnings = list(quote_cache.get("warnings") or [])
    generated_date = _iso(generated_at)[:10]
    if generated_date and run_date and generated_date != run_date:
        warnings.append(f"stale watchlist date: run_date={run_date} generated_date={generated_date}")
    volume_status_counts: dict[str, int] = {}
    macro_support_source_counts: dict[str, int] = {}
    for decision in decisions:
        status = str(decision.get("volume_status") or "unavailable")
        volume_status_counts[status] = volume_status_counts.get(status, 0) + 1
        macro_source = str(decision.get("macro_support_source") or "unavailable")
        macro_support_source_counts[macro_source] = macro_support_source_counts.get(macro_source, 0) + 1
    sector_summary = _sector_summary(decisions)
    unknown_indicator_counts = {
        "orb": sum(1 for decision in decisions if str(decision.get("orb_position") or "UNKNOWN") == "UNKNOWN"),
        "vwap": sum(1 for decision in decisions if str(decision.get("vwap_status") or "UNKNOWN") == "UNKNOWN"),
        "adx": sum(1 for decision in decisions if str(decision.get("adx_status") or "UNKNOWN") == "UNKNOWN"),
        "ema": sum(1 for decision in decisions if str(decision.get("ema_alignment") or "UNKNOWN") == "UNKNOWN"),
        "squeeze": sum(1 for decision in decisions if str(decision.get("squeeze_status") or "UNKNOWN") == "UNKNOWN"),
    }

    return {
        "run_date": run_date,
        "generated_at": _iso(generated_at),
        "watchlist_count": watchlist_count,
        "quotes_count": quotes_count,
        "evaluated_count": len(decisions),
        "skipped_count": len(skipped),
        "missing_count": sum(1 for decision in decisions if str(decision.get("outcome")) == "MISSING_QUOTE"),
        "stale_count": sum(1 for decision in decisions if str(decision.get("outcome")) == "BLOCKED_STALE_QUOTE"),
        "quote_cache_path": quote_cache.get("path"),
        "source": quote_cache.get("source"),
        "mtime": quote_cache.get("mtime"),
        "age_seconds": quote_cache.get("age_seconds"),
        "quotes_loaded_count": quote_cache.get("quotes_loaded_count", quotes_count),
        "schema_detected": quote_cache.get("schema_detected"),
        "warnings": warnings,
        "alert_counts": alert_counts,
        "volume_status_counts": volume_status_counts,
        "macro_support_source_counts": macro_support_source_counts,
        "live_phase_counts": _count_by(decisions, "live_phase"),
        "breakout_by_phase_counts": _breakout_by_phase(decisions),
        "sector_trend_summary": sector_summary,
        "sector_leaders": [
            _candidate_summary(item)
            for item in top_candidates
            if item.get("is_sector_leader")
        ][:max_candidates],
        "sector_weakness": [
            item
            for item in sector_summary.values()
            if str(item.get("trend_status")) == "WEAK"
        ],
        "orb_status_counts": _count_by(decisions, "orb_position"),
        "vwap_status_counts": _count_by(decisions, "vwap_status"),
        "adx_status_counts": _count_by(decisions, "adx_status"),
        "ema_alignment_counts": _count_by(decisions, "ema_alignment"),
        "squeeze_status_counts": _count_by(decisions, "squeeze_status"),
        "fakeout_risk_counts": _count_by(decisions, "fakeout_risk_score"),
        "unknown_indicator_counts": unknown_indicator_counts,
        "opening_gap_risk_count": sum(1 for decision in decisions if str(decision.get("opening_gap_risk")) not in {"", "None", "UNKNOWN"}),
        "top_candidates": [_candidate_summary(item) for item in top_candidates[:10]],
        "top_PRE_BREAKOUT_WATCH": top_for("PRE_BREAKOUT_WATCH"),
        "top_BREAKOUT_CONFIRMED": top_for("BREAKOUT_CONFIRMED"),
        "DO_NOT_CHASE_symbols": [
            str(decision.get("symbol", "")).upper()
            for decision in decisions
            if str(decision.get("outcome")) == "DO_NOT_CHASE"
        ],
        "stale_quote_symbols": [
            str(decision.get("symbol", "")).upper()
            for decision in decisions
            if str(decision.get("outcome")) == "BLOCKED_STALE_QUOTE"
        ],
        "skipped_reasons": [
            {
                "symbol": str(item.get("symbol", "")).upper(),
                **({"status": str(item.get("status"))} if item.get("status") else {}),
                "reason": str(item.get("reason", "skipped")),
                **({"candidate": item.get("candidate")} if item.get("candidate") else {}),
            }
            for item in skipped
        ],
    }


def write_report(path: str | Path, report: dict[str, Any]) -> None:
    report_path = Path(path)
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2, sort_keys=True), encoding="utf-8")
