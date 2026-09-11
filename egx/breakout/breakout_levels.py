"""Pure breakout level calculations for Phase 1."""

from __future__ import annotations

from .breakout_models import BreakoutLevels, WatchlistCandidate


def calculate_breakout_levels(
    candidate: WatchlistCandidate,
    entry_zone_pct: float = 0.006,
    default_t2_ratio: float = 1.02,
) -> BreakoutLevels:
    """Derive executable breakout levels from a pre-session watchlist row.

    The candidate's explicit breakout level wins. Otherwise `scale1` is used
    when present because existing watchlists treat it as the first scale-in
    level above the pre-session entry. If neither exists, entry is used.
    """
    if entry_zone_pct < 0:
        raise ValueError("entry_zone_pct cannot be negative")
    if default_t2_ratio <= 1:
        raise ValueError("default_t2_ratio must be greater than 1")

    breakout = candidate.breakout_level or candidate.scale1 or candidate.entry
    entry_low = breakout
    entry_high = round(entry_low * (1.0 + entry_zone_pct), 4)

    t1 = candidate.t1
    if t1 <= entry_low:
        t1 = round(entry_low * 1.008, 4)

    t2 = candidate.t2
    if t2 is None:
        t2 = round(max(t1 * 1.004, entry_low * default_t2_ratio), 4)

    invalidation = candidate.invalidation
    if invalidation is None:
        invalidation = candidate.sl

    return BreakoutLevels(
        symbol=candidate.symbol,
        breakout=round(breakout, 4),
        entry_low=round(entry_low, 4),
        entry_high=entry_high,
        t1=round(t1, 4),
        sl=round(candidate.sl, 4),
        t2=round(t2, 4) if t2 is not None else None,
        invalidation=round(invalidation, 4) if invalidation is not None else None,
    )
