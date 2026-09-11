"""Dry-run one-shot breakout watcher."""

from __future__ import annotations

import argparse
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .breakout_levels import calculate_breakout_levels
from .breakout_models import BreakoutScoreInput, WatcherState, WatchlistCandidate, empty_outcome_state
from .breakout_report import build_report, write_report
from .breakout_scoring import score_breakout
from .breakout_store import BreakoutStore
from .live_quote_reader import inspect_quote_cache
from .sectors import SYMBOL_SECTOR

from .cairo_time import CAIRO, cairo_date

CAIRO_TZ = CAIRO  # backwards compat alias
HARD_OUTCOMES = {"BLOCKED_STALE_QUOTE", "DO_NOT_CHASE", "MISSING_QUOTE"}
V8_DATA_DIR = Path(os.environ.get("EGX_DATA_DIR") or Path(__file__).resolve().parents[2] / "data")


_cairo_date = cairo_date  # backwards compat alias


def _as_float(value: Any) -> float | None:
    if value is None or value == "":
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _first_float(row: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    for key in keys:
        value = _as_float(row.get(key))
        if value is not None and value > 0:
            return value
    return None


def _first_nonnegative_float(row: dict[str, Any], keys: tuple[str, ...]) -> float | None:
    for key in keys:
        value = _as_float(row.get(key))
        if value is not None and value >= 0:
            return value
    return None


def _first_text(row: dict[str, Any], keys: tuple[str, ...]) -> str:
    for key in keys:
        value = row.get(key)
        if value is not None and str(value).strip():
            return str(value).strip()
    return ""


def _classify_setup(row: dict[str, Any]) -> str:
    from .setup_classifier import classify_setup

    signal_labels = row.get("signal_labels") or row.get("signals") or ()
    if isinstance(signal_labels, int):
        signal_labels = ()
    signals_lower = " ".join(str(s).lower() for s in signal_labels)

    factors: list[str] = []
    if "macd" in signals_lower or "macd_bullish" in str(row.get("factors", "")):
        factors.append("MACD_BULLISH")
    if any(kw in signals_lower for kw in ("high_volume", "volume_spike", "volume")):
        factors.append("VOLUME_SPIKE_HIGH")
    if any(kw in signals_lower for kw in ("strong_trend", "adx", "trend")):
        factors.append("STRONG_TREND")
    if "oversold" in signals_lower or "rsi_oversold" in signals_lower:
        factors.append("RSI_OVERSOLD")

    return classify_setup(factors)


def _candidate_from_row(row: dict[str, Any]) -> WatchlistCandidate:
    signal_labels = row.get("signal_labels") or row.get("signals") or ()
    if isinstance(signal_labels, int):
        signal_labels = ()
    symbol = _first_text(row, ("symbol", "ticker", "name"))
    entry = _first_float(
        row,
        (
            "entry",
            "entry_price",
            "buy_price",
            "price",
            "last",
            "last_price",
            "close",
            "current_price",
            "reference_price",
        ),
    )
    if entry is None:
        raise ValueError("missing entry price")

    t1 = _first_float(row, ("t1", "target", "target1", "tp1", "take_profit"))
    if t1 is None:
        t1 = round(entry * 1.015, 4)
    sl = _first_float(row, ("sl", "stop_loss", "stop", "stoploss", "invalidation"))
    if sl is None:
        sl = round(entry * 0.99, 4)

    setup_type = _classify_setup(row)
    adv_egp = _first_float(row, ("adv_egp", "adv", "daily_value"))
    return WatchlistCandidate(
        symbol=symbol,
        entry=entry,
        t1=t1,
        sl=sl,
        t2=float(row["t2"]) if row.get("t2") is not None else None,
        scale1=float(row["scale1"]) if row.get("scale1") is not None else None,
        breakout_level=float(row["breakout_level"]) if row.get("breakout_level") is not None else None,
        invalidation=float(row["invalidation"]) if row.get("invalidation") is not None else None,
        score_pre=float(row["score_pre"]) if row.get("score_pre") is not None else None,
        avg_volume_20d=_first_float(row, ("avg_volume_20d", "avg_vol_20d", "volume_avg_20d", "vol_ma20")),
        relative_strength=_first_nonnegative_float(row, ("relative_strength", "rs_vs_index", "rs_score")),
        macro_support=_first_nonnegative_float(row, ("macro_support", "macro_score", "index_support")),
        fakeout_risk=_first_nonnegative_float(row, ("fakeout_risk", "fakeout_score")),
        signals=tuple(str(x) for x in signal_labels),
        sector=str(row.get("sector") or SYMBOL_SECTOR.get(str(row.get("symbol", "")).strip().upper(), "")),
        setup_type=setup_type,
        adv_egp=adv_egp,
    )


def _watchlist_rows(payload: Any) -> tuple[list[dict[str, Any]], int]:
    if isinstance(payload, list):
        rows = [{"symbol": item} if isinstance(item, str) else item for item in payload]
        return [row for row in rows if isinstance(row, dict)], len(payload)
    if not isinstance(payload, dict):
        return [], 0

    for key in ("watchlist", "picks", "candidates", "items"):
        value = payload.get(key)
        if isinstance(value, list):
            rows = [{"symbol": item} if isinstance(item, str) else item for item in value]
            return [row for row in rows if isinstance(row, dict)], len(value)
        if isinstance(value, dict):
            rows = [{"symbol": symbol, **row} for symbol, row in value.items() if isinstance(row, dict)]
            return rows, len(value)
    return [], 0


def _get_suppressed_repeaters(current_path: str | Path) -> set[str]:
    current_date = _cairo_date()
    watchlist_dir = Path(current_path).parent if Path(current_path).is_file() else V8_DATA_DIR / "watchlist"
    if not watchlist_dir.exists():
        return set()

    # Find previous 3 trading days
    prev_files = sorted(watchlist_dir.glob("watchlist_*.json"), reverse=True)
    recent = []
    for f in prev_files:
        if len(recent) >= 3:
            break
        date_str = f.stem.replace("watchlist_", "")
        if date_str < current_date:
            recent.append(f)

    if len(recent) < 3:
        return set()

    # Find symbols appearing in ALL of the last 3 watchlists
    symbol_sets = []
    for f in recent:
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
            syms = set()
            for c in d.get("candidates", []):
                sym = (c.get("symbol") or c.get("ticker") or "").upper()
                if sym:
                    syms.add(sym)
            symbol_sets.append(syms)
        except Exception:
            return set()

    if not symbol_sets:
        return set()

    repeaters = symbol_sets[0]
    for s in symbol_sets[1:]:
        repeaters = repeaters & s

    return repeaters


def _load_watchlist_details(path: str | Path) -> tuple[list[WatchlistCandidate], list[dict[str, str]], int]:
    payload = json.loads(Path(path).read_text(encoding="utf-8"))
    rows, watchlist_count = _watchlist_rows(payload)

    # Suppress repeaters: symbols appearing 3+ consecutive days without a live pick
    suppressed_symbols = _get_suppressed_repeaters(path)
    if suppressed_symbols:
        rows = [r for r in rows if _first_text(r, ("symbol", "ticker", "name")).upper() not in suppressed_symbols]

    candidates = []
    skipped = []
    for row in rows:
        symbol = _first_text(row, ("symbol", "ticker", "name")).upper()
        try:
            candidates.append(_candidate_from_row(row))
        except (TypeError, ValueError) as exc:
            safe_row = {
                key: value
                for key, value in row.items()
                if key
                in {
                    "symbol",
                    "ticker",
                    "name",
                    "entry",
                    "entry_price",
                    "buy_price",
                    "price",
                    "last",
                    "last_price",
                    "close",
                    "current_price",
                    "scale1",
                    "t1",
                    "t2",
                    "sl",
                    "stop_loss",
                    "invalidation",
                }
            }
            skipped.append(
                {
                    "symbol": symbol,
                    "status": "SKIPPED_INVALID_CANDIDATE",
                    "reason": str(exc),
                    "candidate": safe_row,
                }
            )

    # FALLBACK: when confluence produces 0 candidates, use gate-passed symbols
    if not candidates and isinstance(payload, dict):
        gate_symbols: list[Any] | None = None
        for key in ("results", "passed", "gate_results", "gate_passed"):
            value = payload.get(key)
            if isinstance(value, list) and value:
                gate_symbols = value
                break

        if gate_symbols:
            import sys

            print(
                "WARNING: Confluence produced 0 candidates; using gate-passed symbols as fallback",
                file=sys.stderr,
            )

            fallback_rows: list[dict[str, Any]] = []
            for item in gate_symbols:
                if isinstance(item, str):
                    fallback_rows.append({"symbol": item})
                elif isinstance(item, dict):
                    if not any(k in item for k in ("symbol", "ticker", "name")):
                        continue
                    fallback_rows.append(item)

            for row in fallback_rows:
                symbol = _first_text(row, ("symbol", "ticker", "name")).upper()
                # ensure bare-string entries get a minimal entry so
                # _candidate_from_row can compute fallback t1/sl defaults
                has_entry_like = any(
                    _as_float(row.get(k)) is not None
                    for k in (
                        "entry", "entry_price", "buy_price", "price",
                        "last", "last_price", "close", "current_price",
                        "reference_price",
                    )
                )
                if not has_entry_like:
                    row = dict(row)
                    row["entry"] = 1.0  # bare-minimum placeholder; live quote will drive scoring
                try:
                    candidates.append(_candidate_from_row(row))
                except (TypeError, ValueError) as exc:
                    safe_row = {
                        key: value
                        for key, value in row.items()
                        if key
                        in {
                            "symbol",
                            "ticker",
                            "name",
                            "entry",
                            "entry_price",
                            "buy_price",
                            "price",
                            "last",
                            "last_price",
                            "close",
                            "current_price",
                            "scale1",
                            "t1",
                            "t2",
                            "sl",
                            "stop_loss",
                            "invalidation",
                        }
                    }
                    skipped.append(
                        {
                            "symbol": symbol,
                            "status": "SKIPPED_INVALID_CANDIDATE",
                            "reason": str(exc),
                            "candidate": safe_row,
                        }
                    )

    return candidates, skipped, watchlist_count


def _load_bot_signals(date_str: str) -> set[str]:
    bot_signals_path = V8_DATA_DIR / "bot_signals" / f"bot_signals_{date_str}.json"
    try:
        data = json.loads(bot_signals_path.read_text(encoding="utf-8"))
        return {s.get("symbol", "").upper() for s in data if s.get("symbol")}
    except (FileNotFoundError, json.JSONDecodeError, OSError):
        return set()


def _load_adv_lookup() -> dict[str, float]:
    try:
        path = V8_DATA_DIR / "liquid_universe.json"
        data = json.loads(path.read_text(encoding="utf-8"))
        return {u["ticker"]: u["adv_egp"] for u in data.get("universe", []) if u.get("liquid")}
    except Exception:
        return {}


def _load_bot_candidate(sym: str, bot_path: str | Path, adv_lookup: dict[str, float]) -> WatchlistCandidate | None:
    try:
        data = json.loads(Path(bot_path).read_text(encoding="utf-8"))
        for s in data:
            if s.get("symbol", "").upper() == sym.upper():
                entry = s.get("entry", 0) or 0
                t1 = s.get("t1", 0) or round(entry * 1.015, 4)
                sl = s.get("sl", 0) or round(entry * 0.99, 4)
                adv = adv_lookup.get(sym.upper(), 0)
                if adv < 10_000_000:
                    return None  # skip illiquid
                return WatchlistCandidate(
                    symbol=sym, entry=entry, t1=t1, sl=sl,
                    setup_type="BOT_ONLY_" + s.get("setup", "OTHER"),
                    signals=("BOT_GOLDEN",),
                    adv_egp=adv,
                )
    except Exception:
        pass
    return None


def load_watchlist(path: str | Path) -> list[WatchlistCandidate]:
    candidates, _, _ = _load_watchlist_details(path)
    # Cross-reference with bot golden signals — boost confirmed, add missing
    date_str = _cairo_date()
    bot_symbols = _load_bot_signals(date_str)
    bot_signals_path = V8_DATA_DIR / "bot_signals" / f"bot_signals_{date_str}.json"
    existing_syms = {c.symbol.upper() for c in candidates}
    for c in candidates:
        if c.symbol.upper() in bot_symbols:
            object.__setattr__(c, "setup_type", "BOT_CONFIRMED_" + c.setup_type)
    # Inject bot-only tickers not in the watchlist (ADV lookup loaded once)
    adv_lookup = _load_adv_lookup()
    for sym in sorted(bot_symbols - existing_syms):
        bc = _load_bot_candidate(sym, bot_signals_path, adv_lookup)
        if bc:
            candidates.append(bc)
    # Sort: bot-confirmed first, then by setup quality
    setup_order = {"BOT_CONFIRMED_MACD_STRONG": 0, "BOT_CONFIRMED_MACD_TREND": 1,
                   "BOT_CONFIRMED_MACD_VOLUME": 2, "BOT_CONFIRMED_MACD_BASIC": 3,
                   "BOT_ONLY_MACD_STRONG": 4, "BOT_ONLY_MACD_TREND": 5,
                   "BOT_ONLY_MACD_VOLUME": 6, "BOT_ONLY_MACD_BASIC": 7,
                   "MACD_STRONG": 8, "MACD_TREND": 9, "MACD_VOLUME": 10,
                   "MACD_BASIC": 11, "TREND_FOLLOW": 12, "OTHER": 13}
    candidates.sort(key=lambda c: setup_order.get(c.setup_type, 14))
    return candidates


def _clamp_score(value: float | None, default: float) -> float:
    if value is None:
        return default
    return max(0.0, min(1.0, float(value)))


def _clamp_total(value: float) -> float:
    return round(max(0.0, min(100.0, value)), 2)


def live_phase_context(now: datetime) -> dict[str, Any]:
    """Classify the Cairo live session phase for dry-run confirmation."""
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)
    cairo_now = now.astimezone(CAIRO_TZ)
    market_open = cairo_now.replace(hour=10, minute=0, second=0, microsecond=0)
    minutes_since_open = int((cairo_now - market_open).total_seconds() // 60)

    if minutes_since_open < 0:
        phase = "PRE_OPEN"
        modifier = -10.0
    elif minutes_since_open < 15:
        phase = "OPENING_NOISE"
        modifier = -10.0
    elif minutes_since_open < 45:
        phase = "STABILIZATION"
        modifier = 0.0
    elif minutes_since_open < 90:
        phase = "BREAKOUT_DISCOVERY"
        modifier = 3.0
    elif minutes_since_open < 210:
        phase = "MIDDAY_FOLLOW_THROUGH"
        modifier = 0.0
    elif minutes_since_open < 270:
        phase = "LATE_SESSION_RISK"
        modifier = -5.0
    else:
        phase = "POST_SESSION"
        modifier = -10.0

    return {
        "live_phase": phase,
        "minutes_since_open": minutes_since_open,
        "phase_confidence_modifier": modifier,
    }


def _unknown_live_indicators() -> dict[str, Any]:
    return {
        "orb_high": None,
        "orb_low": None,
        "orb_ready": False,
        "orb_position": "UNKNOWN",
        "orb_breakout_confirmed": None,
        "orb_gap_risk": "UNKNOWN",
        "vwap": None,
        "price_vs_vwap_pct": None,
        "vwap_status": "UNKNOWN",
        "vwap_deviation_risk": "UNKNOWN",
        "vwap_support_confirmed": None,
        "adx_14": None,
        "plus_di_14": None,
        "minus_di_14": None,
        "adx_status": "UNKNOWN",
        "dmi_bias": "UNKNOWN",
        "ema_9": None,
        "ema_20": None,
        "ema_50": None,
        "ema_200": None,
        "ema_alignment": "UNKNOWN",
        "ema_trend_score": None,
        "squeeze_on": None,
        "squeeze_fired": None,
        "atr_compression": None,
        "volatility_expansion_score": None,
        "squeeze_status": "UNKNOWN",
        "recent_equal_highs": None,
        "recent_equal_lows": None,
        "swept_high_then_closed_below": None,
        "swept_low_then_recovered": None,
        "failed_breakout": False,
        "fakeout_risk_score": None,
        "opening_gap_risk": "UNKNOWN",
    }


def _history_points(
    records: list[dict[str, Any]],
    *,
    date: str,
    symbol: str,
    current: dict[str, Any],
) -> list[dict[str, Any]]:
    symbol = symbol.strip().upper()
    points = [
        record
        for record in records
        if str(record.get("date")) == date
        and str(record.get("symbol", "")).upper() == symbol
        and record.get("price") is not None
    ]
    points.append(current)
    points.sort(key=lambda item: str(item.get("quote_time") or item.get("last_update_time") or ""))
    return points


def _compute_vwap(points: list[dict[str, Any]]) -> float | None:
    """Compute VWAP from persisted snapshots when volume deltas are available."""
    usable = [
        (float(point["price"]), float(point["volume"]))
        for point in points
        if point.get("price") is not None and point.get("volume") is not None and float(point["volume"]) > 0
    ]
    if len(usable) < 3:
        return None
    weighted = 0.0
    total_volume = 0.0
    previous_volume = 0.0
    for price, cumulative_volume in usable:
        delta = cumulative_volume - previous_volume
        previous_volume = cumulative_volume
        if delta <= 0:
            continue
        weighted += price * delta
        total_volume += delta
    if total_volume <= 0:
        return None
    return round(weighted / total_volume, 4)


def _live_indicator_fields(
    *,
    date: str,
    candidate: WatchlistCandidate,
    quote: Any,
    levels: Any,
    phase: dict[str, Any],
    previous: dict[str, Any] | None,
    store_records: list[dict[str, Any]],
) -> dict[str, Any]:
    fields = _unknown_live_indicators()
    current = {
        "date": date,
        "symbol": candidate.symbol,
        "price": quote.price,
        "volume": quote.volume,
        "quote_time": _iso(quote.quote_time),
        **phase,
    }
    points = _history_points(store_records, date=date, symbol=candidate.symbol, current=current)

    opening_points = [
        point
        for point in points
        if 0 <= int(point.get("minutes_since_open") or -999) <= 15
    ]
    if len(opening_points) >= 2:
        orb_high = max(float(point["price"]) for point in opening_points if point.get("price") is not None)
        orb_low = min(float(point["price"]) for point in opening_points if point.get("price") is not None)
        fields["orb_high"] = round(orb_high, 4)
        fields["orb_low"] = round(orb_low, 4)
        fields["orb_ready"] = int(phase["minutes_since_open"]) >= 15
        if quote.price > orb_high:
            fields["orb_position"] = "ABOVE_ORB_HIGH"
        elif quote.price < orb_low:
            fields["orb_position"] = "BELOW_ORB_LOW"
        else:
            fields["orb_position"] = "INSIDE_ORB"
        fields["orb_breakout_confirmed"] = fields["orb_ready"] and quote.price > orb_high
        fields["orb_gap_risk"] = "HIGH" if phase["live_phase"] == "OPENING_NOISE" and quote.price >= levels.breakout else "LOW"
        fields["opening_gap_risk"] = fields["orb_gap_risk"]

    vwap = _compute_vwap(points)
    if vwap is not None:
        price_vs_vwap = round((quote.price / vwap - 1.0) * 100.0, 2)
        fields["vwap"] = vwap
        fields["price_vs_vwap_pct"] = price_vs_vwap
        if price_vs_vwap > 2.5:
            fields["vwap_status"] = "EXTENDED_ABOVE_VWAP"
            fields["vwap_deviation_risk"] = "HIGH"
        elif price_vs_vwap >= 0:
            fields["vwap_status"] = "ABOVE_VWAP"
            fields["vwap_deviation_risk"] = "LOW"
        else:
            fields["vwap_status"] = "BELOW_VWAP"
            fields["vwap_deviation_risk"] = "MEDIUM"
        fields["vwap_support_confirmed"] = price_vs_vwap >= 0

    previous_outcome = str(previous.get("outcome", "")) if previous else ""
    if previous_outcome in {WatcherState.BREAKOUT_CONFIRMED.value, WatcherState.PRE_BREAKOUT_WATCH.value}:
        failed = quote.price < levels.breakout
        fields["failed_breakout"] = failed
        fields["fakeout_risk_score"] = 0.75 if failed else 0.25
        fields["swept_high_then_closed_below"] = failed
    return fields


def _score_defaults(candidate: WatchlistCandidate, quote_volume: float | None) -> dict[str, float | str | None]:
    signal_strength = min(1.0, len(candidate.signals) / 8.0) if candidate.signals else 0.5
    pre_score = min(1.0, max(0.0, (candidate.score_pre or 7.0) / 10.0))
    volume_ratio = None
    volume_status = "unknown_history"
    if quote_volume is None:
        volume_status = "missing_volume"
    elif quote_volume <= 0:
        volume_status = "zero_volume"
    elif candidate.avg_volume_20d:
        volume_ratio = quote_volume / candidate.avg_volume_20d
        volume_status = "known_confirmed" if volume_ratio >= 1.5 else "known_low"
    return {
        "relative_strength": _clamp_score(candidate.relative_strength, max(signal_strength, pre_score)),
        "relative_strength_source": "candidate" if candidate.relative_strength is not None else "signals_or_pre_score",
        "macro_support": _clamp_score(candidate.macro_support, 0.5),
        "macro_support_source": "candidate" if candidate.macro_support is not None else "default_neutral",
        "volume_ratio": volume_ratio,
        "volume_status": volume_status,
        "fakeout_risk": _clamp_score(candidate.fakeout_risk, 0.25),
        "fakeout_risk_source": "candidate" if candidate.fakeout_risk is not None else "default_low",
    }


def _sector_key(candidate: WatchlistCandidate) -> str:
    sector = candidate.sector.strip().upper()
    return sector or "UNKNOWN"


def _sector_trend_status(score: float, count: int, sector: str) -> str:
    if sector == "UNKNOWN" or count < 2:
        return "UNKNOWN"
    if score >= 0.68:
        return "STRONG_UP"
    if score >= 0.56:
        return "MILD_UP"
    if score >= 0.44:
        return "NEUTRAL"
    return "WEAK"


def _build_sector_context(
    candidates: list[WatchlistCandidate],
    quotes: dict[str, Any],
) -> dict[str, dict[str, Any]]:
    """Learn simple live sector strength from current watchlist and quote cache."""
    sectors: dict[str, list[dict[str, Any]]] = {}
    for candidate in candidates:
        sector = _sector_key(candidate)
        quote = quotes.get(candidate.symbol)
        # Only compute volume_status — skip full _score_defaults (called again in evaluate_once)
        vol = quote.volume if quote is not None else None
        if vol is None:
            volume_confirmed = False
        elif vol <= 0:
            volume_confirmed = False
        elif candidate.avg_volume_20d:
            volume_confirmed = (vol / candidate.avg_volume_20d) >= 1.5
        else:
            volume_confirmed = False
        change_pct = None
        above_entry = False
        if quote is not None and candidate.entry > 0:
            change_pct = (quote.price / candidate.entry - 1.0) * 100.0
            above_entry = quote.price >= candidate.entry
        sectors.setdefault(sector, []).append(
            {
                "symbol": candidate.symbol,
                "sector": sector,
                "change_pct": change_pct,
                "above_entry": above_entry,
                "volume_confirmed": volume_confirmed,
            }
        )

    context: dict[str, dict[str, Any]] = {}
    for sector, rows in sectors.items():
        count = len(rows)
        known_changes = [float(row["change_pct"]) for row in rows if row["change_pct"] is not None]
        avg_change = round(sum(known_changes) / len(known_changes), 2) if known_changes else 0.0
        above_entry_rate = sum(1 for row in rows if row["above_entry"]) / count if count else 0.0
        volume_rate = sum(1 for row in rows if row["volume_confirmed"]) / count if count else 0.0
        strength_score = _clamp_score(
            0.50 + (avg_change / 8.0) + ((above_entry_rate - 0.5) * 0.30) + (volume_rate * 0.20),
            0.5,
        )
        status = _sector_trend_status(strength_score, count, sector)
        ranked = sorted(
            rows,
            key=lambda row: (
                float(row["change_pct"]) if row["change_pct"] is not None else -999.0,
                1 if row["above_entry"] else 0,
                1 if row["volume_confirmed"] else 0,
            ),
            reverse=True,
        )
        for rank, row in enumerate(ranked, start=1):
            symbol = str(row["symbol"])
            stock_change = float(row["change_pct"]) if row["change_pct"] is not None else 0.0
            context[symbol] = {
                "sector": sector,
                "sector_live_strength_score": round(strength_score, 3),
                "sector_momentum_rank": rank,
                "sector_candidates_count": count,
                "sector_breakout_count": 0,
                "sector_pre_breakout_count": 0,
                "sector_avg_change_pct": avg_change,
                "sector_volume_confirmation_rate": round(volume_rate, 3),
                "sector_trend_status": status,
                "is_sector_leader": status in {"STRONG_UP", "MILD_UP"} and rank == 1,
                "sector_relative_strength_rank": rank,
                "stock_vs_sector_strength": round(stock_change - avg_change, 2),
            }
    return context


def _sector_modifier(sector_fields: dict[str, Any]) -> float:
    status = str(sector_fields.get("sector_trend_status") or "UNKNOWN")
    modifier = {
        "STRONG_UP": 8.0,
        "MILD_UP": 4.0,
        "NEUTRAL": 0.0,
        "WEAK": -6.0,
        "UNKNOWN": 0.0,
    }.get(status, 0.0)
    if sector_fields.get("is_sector_leader"):
        modifier += 2.0
    return modifier


def _outcome_from_adjusted_score(score: float) -> str:
    if score >= 80.0:
        return WatcherState.BREAKOUT_CONFIRMED.value
    if score >= 65.0:
        return WatcherState.PRE_BREAKOUT_WATCH.value
    return WatcherState.LOG_ONLY.value


def _apply_live_confirmation_context(
    *,
    base_outcome: str,
    base_score: float,
    phase: dict[str, Any],
    sector_fields: dict[str, Any],
    volume_status: str,
    price: float,
    breakout: float,
) -> dict[str, Any]:
    """Apply dry-run live-only modifiers after core hard gates have passed."""
    reason_codes = [f"base_outcome:{base_outcome}", f"phase:{phase['live_phase']}"]
    if base_outcome in HARD_OUTCOMES:
        return {
            "score": base_score,
            "outcome": base_outcome,
            "base_score": base_score,
            "score_modifier_total": 0.0,
            "sector_score_modifier": 0.0,
            "reason_codes": reason_codes + ["hard_gate_preserved"],
        }

    phase_modifier = float(phase["phase_confidence_modifier"])
    sector_score_modifier = _sector_modifier(sector_fields)
    adjusted = _clamp_total(base_score + phase_modifier + sector_score_modifier)
    outcome = _outcome_from_adjusted_score(adjusted)

    if sector_score_modifier:
        reason_codes.append(f"sector_modifier:{sector_score_modifier:+.1f}")
    if phase_modifier:
        reason_codes.append(f"phase_modifier:{phase_modifier:+.1f}")

    if phase["live_phase"] == "OPENING_NOISE" and outcome == WatcherState.BREAKOUT_CONFIRMED.value:
        strong_opening_confirmation = (
            volume_status == "known_confirmed"
            and str(sector_fields.get("sector_trend_status")) in {"STRONG_UP", "MILD_UP"}
            and price >= breakout
            and base_score >= 90.0
        )
        if not strong_opening_confirmation:
            outcome = WatcherState.PRE_BREAKOUT_WATCH.value
            reason_codes.append("opening_noise_demoted_confirmed")
    elif (
        outcome == WatcherState.BREAKOUT_CONFIRMED.value
        and base_outcome != WatcherState.BREAKOUT_CONFIRMED.value
        and volume_status != "known_confirmed"
    ):
        outcome = WatcherState.PRE_BREAKOUT_WATCH.value
        reason_codes.append("confirmed_requires_known_volume_when_boosted")

    return {
        "score": adjusted,
        "outcome": outcome,
        "base_score": base_score,
        "score_modifier_total": round(adjusted - base_score, 2),
        "sector_score_modifier": sector_score_modifier,
        "reason_codes": reason_codes,
    }


def _apply_sector_outcome_counts(decisions: list[dict[str, Any]]) -> None:
    by_sector: dict[str, dict[str, int]] = {}
    for decision in decisions:
        sector = str(decision.get("sector") or "UNKNOWN")
        counts = by_sector.setdefault(sector, {"breakout": 0, "pre_breakout": 0})
        if decision.get("outcome") == WatcherState.BREAKOUT_CONFIRMED.value:
            counts["breakout"] += 1
        if decision.get("outcome") == WatcherState.PRE_BREAKOUT_WATCH.value:
            counts["pre_breakout"] += 1
    for decision in decisions:
        counts = by_sector.get(str(decision.get("sector") or "UNKNOWN"), {})
        decision["sector_breakout_count"] = counts.get("breakout", 0)
        decision["sector_pre_breakout_count"] = counts.get("pre_breakout", 0)


def _iso(dt: datetime) -> str:
    return dt.isoformat()


def _pct(price: float, entry: float) -> float:
    if entry <= 0:
        return 0.0
    return round((price / entry - 1.0) * 100.0, 2)


def _tracking_from_previous(previous: dict[str, Any] | None) -> dict[str, Any]:
    state = empty_outcome_state()
    if not previous:
        return state
    for key in state:
        if key in previous:
            state[key] = previous[key]
    return state


def _safe_candidate_fields(candidate: WatchlistCandidate) -> dict[str, Any]:
    fields = {
        "entry": candidate.entry,
        "t1": candidate.t1,
        "sl": candidate.sl,
    }
    for key in ("scale1", "t2", "breakout_level", "invalidation", "score_pre"):
        value = getattr(candidate, key)
        if value is not None:
            fields[key] = value
    for key in ("avg_volume_20d", "relative_strength", "macro_support", "fakeout_risk"):
        value = getattr(candidate, key)
        if value is not None:
            fields[key] = value
    return fields


def _apply_tracking(
    *,
    base: dict[str, Any],
    previous: dict[str, Any] | None,
    price: float,
    now: datetime,
) -> dict[str, Any]:
    state = _tracking_from_previous(previous)
    move_pct = _pct(price, float(base["breakout"]))
    state["max_profit_pct"] = max(float(state["max_profit_pct"]), move_pct)
    state["max_drawdown_pct"] = min(float(state["max_drawdown_pct"]), move_pct)

    previous_outcome = str(previous.get("outcome", "")) if previous else ""
    outcome = str(base["outcome"])
    if outcome == WatcherState.BLOCKED_STALE_QUOTE.value:
        state["last_update_time"] = _iso(now)
        base.update(state)
        return base
    if outcome == WatcherState.DO_NOT_CHASE.value and previous is None:
        state["last_update_time"] = _iso(now)
        base.update(state)
        return base

    if price >= float(base["t1"]):
        state["hit_T1"] = True
        outcome = WatcherState.T1_HIT.value
    if base.get("t2") is not None and price >= float(base["t2"]):
        state["hit_T2"] = True
        outcome = WatcherState.T2_HIT.value
    if price <= float(base["sl"]):
        state["hit_SL"] = True
        outcome = WatcherState.SL_HIT.value
    elif previous_outcome == WatcherState.BREAKOUT_CONFIRMED.value and price < float(base["breakout"]):
        state["false_breakout"] = True
        outcome = WatcherState.BREAKOUT_FAILED.value

    alert_states = {
        WatcherState.PRE_BREAKOUT_WATCH.value,
        WatcherState.BREAKOUT_CONFIRMED.value,
        WatcherState.T1_HIT.value,
        WatcherState.T2_HIT.value,
        WatcherState.SL_HIT.value,
        WatcherState.BREAKOUT_FAILED.value,
    }
    if state["first_alert_time"] is None and outcome in alert_states:
        state["first_alert_time"] = _iso(now)
    state["last_update_time"] = _iso(now)

    final_states = {
        WatcherState.T2_HIT.value,
        WatcherState.SL_HIT.value,
        WatcherState.BREAKOUT_FAILED.value,
    }
    if outcome in final_states:
        state["resolved_at"] = _iso(now)
        state["final_status"] = outcome

    base["outcome"] = outcome
    base.update(state)
    return base


def evaluate_once(
    date: str,
    watchlist_path: str | Path,
    quotes_path: str | Path,
    out_path: str | Path,
    *,
    now: datetime | None = None,
    dry_run: bool = True,
    report_out: str | Path | None = None,
    max_candidates: int | None = None,
    min_score: float = 0.0,
) -> list[dict[str, Any]]:
    """Evaluate all watchlist candidates once and append dry-run decisions."""
    now = now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now = now.replace(tzinfo=timezone.utc)

    candidates, skipped, watchlist_count = _load_watchlist_details(watchlist_path)
    if max_candidates is not None:
        candidates = candidates[:max(0, max_candidates)]
    quote_cache = inspect_quote_cache(quotes_path, now=now)
    quotes = quote_cache.quotes
    phase = live_phase_context(now)
    sector_context = _build_sector_context(candidates, quotes)
    store = BreakoutStore(out_path)
    store_records = store.read_records()
    decisions = []

    for candidate in candidates:
        quote = quotes.get(candidate.symbol)
        try:
            levels = calculate_breakout_levels(candidate)
        except ValueError as exc:
            skipped.append(
                {
                    "symbol": candidate.symbol,
                    "status": "SKIPPED_INVALID_LEVELS",
                    "reason": str(exc),
                    "candidate": _safe_candidate_fields(candidate),
                }
            )
            continue
        previous = store.latest_for(date, candidate.symbol)
        if quote is None:
            decision = {
                "date": date,
                "symbol": candidate.symbol,
                "outcome": "MISSING_QUOTE",
                "score": 0.0,
                "base_score": 0.0,
                "score_modifier_total": 0.0,
                "dry_run": dry_run,
                "suppressed": store.has_emitted(date, candidate.symbol, "MISSING_QUOTE"),
                "reason": "missing quote",
                **phase,
                **sector_context.get(candidate.symbol, {"sector": _sector_key(candidate)}),
                **_unknown_live_indicators(),
                "reason_codes": ["missing_quote", f"phase:{phase['live_phase']}"],
            }
            decision.update(_tracking_from_previous(previous))
        else:
            defaults = _score_defaults(candidate, quote.volume)
            score = score_breakout(
                BreakoutScoreInput(
                    levels=levels,
                    quote=quote,
                    now=now,
                    relative_strength=float(defaults["relative_strength"]),
                    macro_support=float(defaults["macro_support"]),
                    volume_ratio=defaults["volume_ratio"] if isinstance(defaults["volume_ratio"], float) else None,
                    fakeout_risk=float(defaults["fakeout_risk"]),
                )
            )
            sector_fields = sector_context.get(candidate.symbol, {"sector": _sector_key(candidate)})
            live_adjusted = _apply_live_confirmation_context(
                base_outcome=score.outcome.value,
                base_score=score.total,
                phase=phase,
                sector_fields=sector_fields,
                volume_status=str(defaults["volume_status"]),
                price=quote.price,
                breakout=levels.breakout,
            )
            decision = {
                "date": date,
                "symbol": candidate.symbol,
                "outcome": live_adjusted["outcome"],
                "score": live_adjusted["score"],
                "base_outcome": score.outcome.value,
                "base_score": live_adjusted["base_score"],
                "score_modifier_total": live_adjusted["score_modifier_total"],
                "sector_score_modifier": live_adjusted["sector_score_modifier"],
                "reason_codes": live_adjusted["reason_codes"],
                "dry_run": dry_run,
                "suppressed": store.has_emitted(date, candidate.symbol, str(live_adjusted["outcome"])),
                "reason": score.reason,
                "price": quote.price,
                "quote_time": _iso(quote.quote_time),
                "source": quote.source,
                "volume": quote.volume,
                "quote_open": quote.open,
                "quote_high": quote.high,
                "quote_low": quote.low,
                "quote_change_pct": quote.change_pct,
                "volume_ratio": defaults["volume_ratio"],
                "volume_status": defaults["volume_status"],
                "relative_strength": defaults["relative_strength"],
                "relative_strength_source": defaults["relative_strength_source"],
                "macro_support": defaults["macro_support"],
                "macro_support_source": defaults["macro_support_source"],
                "fakeout_risk": defaults["fakeout_risk"],
                "fakeout_risk_source": defaults["fakeout_risk_source"],
                "breakout": levels.breakout,
                "entry_high": levels.entry_high,
                "t1": levels.t1,
                "t2": levels.t2,
                "sl": levels.sl,
                "invalidation": levels.invalidation,
                **phase,
                **sector_fields,
                **_live_indicator_fields(
                    date=date,
                    candidate=candidate,
                    quote=quote,
                    levels=levels,
                    phase=phase,
                    previous=previous,
                    store_records=store_records,
                ),
            }
            decision = _apply_tracking(base=decision, previous=previous, price=quote.price, now=now)
            decision["suppressed"] = store.has_emitted(date, candidate.symbol, str(decision["outcome"]))

        store.append(decision)
        decisions.append(decision)

    _apply_sector_outcome_counts(decisions)

    if report_out is not None:
        report = build_report(
            run_date=date,
            generated_at=now,
            watchlist_count=watchlist_count,
            quotes_count=len(quotes),
            decisions=decisions,
            skipped=skipped,
            max_candidates=max_candidates or 10,
            min_score=min_score,
            quote_cache=quote_cache.report_metadata(),
        )
        write_report(report_out, report)

    return decisions


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Dry-run Alpha-EGX breakout watcher")
    parser.add_argument("--date", required=True)
    parser.add_argument("--dry-run", action="store_true", required=True)
    parser.add_argument("--once", action="store_true", required=True)
    parser.add_argument("--watchlist", type=Path, required=True)
    parser.add_argument("--quotes", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--report-out", type=Path)
    parser.add_argument("--max-candidates", type=int)
    parser.add_argument("--min-score", type=float, default=0.0)
    args = parser.parse_args(argv)

    report_out = args.report_out or Path(f"alpha_egx_v8/data/breakout_watcher/dry_run_report_{args.date}.json")
    decisions = evaluate_once(
        args.date,
        args.watchlist,
        args.quotes,
        args.out,
        dry_run=args.dry_run,
        report_out=report_out,
        max_candidates=args.max_candidates,
        min_score=args.min_score,
    )
    print(json.dumps({"date": args.date, "decisions": decisions, "report_out": str(report_out)}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
