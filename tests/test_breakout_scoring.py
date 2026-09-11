from datetime import datetime, timedelta, timezone

from egx.breakout.breakout_models import AlertOutcome, BreakoutLevels, BreakoutScoreInput, LiveQuote
from egx.breakout.breakout_scoring import score_breakout


def _levels():
    return BreakoutLevels(
        symbol="ASPI",
        breakout=10.0,
        entry_low=10.0,
        entry_high=10.08,
        t1=10.3,
        t2=10.6,
        sl=9.85,
        invalidation=9.85,
    )


def _inputs(price=10.0, volume_ratio=1.6, age_seconds=10, relative_strength=1.0, macro_support=1.0, fakeout_risk=0.0):
    now = datetime(2026, 5, 13, 8, 0, tzinfo=timezone.utc)
    return BreakoutScoreInput(
        levels=_levels(),
        quote=LiveQuote(
            symbol="ASPI",
            price=price,
            quote_time=now - timedelta(seconds=age_seconds),
            volume=100_000 if volume_ratio is not None else None,
        ),
        now=now,
        relative_strength=relative_strength,
        macro_support=macro_support,
        volume_ratio=volume_ratio,
        fakeout_risk=fakeout_risk,
    )


def test_stale_quote_blocks_alert_eligibility():
    score = score_breakout(_inputs(age_seconds=120))

    assert score.outcome == AlertOutcome.BLOCKED_STALE_QUOTE
    assert score.total == 0


def test_too_far_above_entry_zone_gives_do_not_chase():
    score = score_breakout(_inputs(price=10.09))

    assert score.outcome == AlertOutcome.DO_NOT_CHASE
    assert score.reason == "price above entry zone"


def test_missing_volume_reduces_score_but_does_not_block():
    with_volume = score_breakout(_inputs(volume_ratio=1.6))
    missing_volume = score_breakout(_inputs(volume_ratio=None))

    assert with_volume.volume_confirmation == 15.0
    assert missing_volume.volume_confirmation == 7.5
    assert missing_volume.outcome != AlertOutcome.BLOCKED_STALE_QUOTE
    assert missing_volume.outcome != AlertOutcome.DO_NOT_CHASE
    assert missing_volume.total < with_volume.total


def test_score_components_sum_to_100_weighting():
    score = score_breakout(_inputs())

    assert score.breakout_proximity == 25.0
    assert score.relative_strength == 20.0
    assert score.volume_confirmation == 15.0
    assert score.macro_support == 15.0
    assert score.risk_reward == 10.0
    assert score.not_extended == 10.0
    assert score.fakeout_risk_low == 5.0
    assert score.total == 100.0
    assert score.outcome == AlertOutcome.BREAKOUT_CONFIRMED


def test_pre_breakout_watch_for_65_to_79_score():
    score = score_breakout(
        _inputs(
            price=9.96,
            volume_ratio=1.0,
            relative_strength=0.8,
            macro_support=0.6,
            fakeout_risk=0.4,
        )
    )

    assert 65 <= score.total < 80
    assert score.outcome == AlertOutcome.PRE_BREAKOUT_WATCH


def test_log_only_below_65():
    score = score_breakout(
        _inputs(
            price=9.82,
            volume_ratio=0.2,
            relative_strength=0.2,
            macro_support=0.2,
            fakeout_risk=0.9,
        )
    )

    assert score.total < 65
    assert score.outcome == AlertOutcome.LOG_ONLY
