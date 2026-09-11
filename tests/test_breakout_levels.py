from egx.breakout.breakout_levels import calculate_breakout_levels
from egx.breakout.breakout_models import WatchlistCandidate


def test_calculate_breakout_levels_uses_scale1_as_breakout_when_present():
    candidate = WatchlistCandidate(symbol="ASPI", entry=10.0, scale1=10.08, t1=10.25, sl=9.85)

    levels = calculate_breakout_levels(candidate)

    assert levels.symbol == "ASPI"
    assert levels.breakout == 10.08
    assert levels.entry_low == 10.08
    assert levels.entry_high > levels.entry_low
    assert levels.sl == 9.85
    assert levels.t1 == 10.25
    assert levels.t2 > levels.t1
    assert levels.invalidation == 9.85


def test_calculate_breakout_levels_explicit_breakout_wins_over_scale1():
    candidate = WatchlistCandidate(
        symbol="ASPI",
        entry=10.0,
        scale1=10.08,
        breakout_level=10.12,
        t1=10.25,
        sl=9.85,
    )

    levels = calculate_breakout_levels(candidate)

    assert levels.breakout == 10.12
    assert levels.entry_low == 10.12


def test_calculate_breakout_levels_raises_t1_when_scale_breakout_exceeds_candidate_t1():
    candidate = WatchlistCandidate(symbol="ASPI", entry=10.0, scale1=10.3, t1=10.2, sl=9.85)

    levels = calculate_breakout_levels(candidate)

    assert levels.t1 > levels.entry_low
    assert levels.sl < levels.entry_low < levels.t1
