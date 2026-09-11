from datetime import datetime, timedelta, timezone

import pytest

from egx.breakout.breakout_models import (
    BreakoutLevels,
    BreakoutScoreInput,
    LiveQuote,
    WatcherState,
    WatchlistCandidate,
    empty_outcome_state,
)


def test_watchlist_candidate_validates_sl_entry_t1_order():
    with pytest.raises(ValueError, match="SL < entry < T1"):
        WatchlistCandidate(symbol="ASPI", entry=10.0, t1=9.9, sl=9.5)


def test_watchlist_candidate_validates_t2_above_t1():
    with pytest.raises(ValueError, match="T2 must be greater than T1"):
        WatchlistCandidate(symbol="ASPI", entry=10.0, t1=10.2, sl=9.8, t2=10.1)


def test_breakout_levels_validate_executable_order():
    with pytest.raises(ValueError, match="SL < entry < T1"):
        BreakoutLevels(symbol="ASPI", breakout=10.0, entry_low=10.0, entry_high=10.05, t1=9.9, sl=9.8)


def test_live_quote_staleness_uses_quote_age():
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    fresh = LiveQuote(symbol="ASPI", price=10.1, quote_time=now - timedelta(seconds=30))
    stale = LiveQuote(symbol="ASPI", price=10.1, quote_time=now - timedelta(seconds=120))

    assert fresh.is_stale(now, 90) is False
    assert stale.is_stale(now, 90) is True


def test_score_input_rejects_symbol_mismatch():
    levels = BreakoutLevels(symbol="ASPI", breakout=10.0, entry_low=10.0, entry_high=10.05, t1=10.2, sl=9.8)
    quote = LiveQuote(symbol="COMI", price=10.0, quote_time=datetime.now(timezone.utc))

    with pytest.raises(ValueError, match="symbols must match"):
        BreakoutScoreInput(levels=levels, quote=quote, now=datetime.now(timezone.utc))


def test_watcher_state_includes_phase3_lifecycle_values():
    assert [state.value for state in WatcherState] == [
        "WATCH",
        "PRE_BREAKOUT_WATCH",
        "BREAKOUT_CONFIRMED",
        "DO_NOT_CHASE",
        "T1_HIT",
        "T2_HIT",
        "SL_HIT",
        "BREAKOUT_FAILED",
        "BLOCKED_STALE_QUOTE",
        "LOG_ONLY",
    ]


def test_empty_outcome_state_has_tracking_fields():
    state = empty_outcome_state()

    assert state["max_profit_pct"] == 0.0
    assert state["max_drawdown_pct"] == 0.0
    assert state["hit_T1"] is False
    assert state["hit_T2"] is False
    assert state["hit_SL"] is False
    assert state["false_breakout"] is False
    assert state["first_alert_time"] is None
    assert state["last_update_time"] is None
    assert state["resolved_at"] is None
    assert state["final_status"] is None
