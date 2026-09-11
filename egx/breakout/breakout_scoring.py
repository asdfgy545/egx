"""Pure 0-100 breakout scoring for Phase 1."""

from __future__ import annotations

from .breakout_models import AlertOutcome, BreakoutScore, BreakoutScoreInput


def _clamp(value: float, low: float = 0.0, high: float = 1.0) -> float:
    return max(low, min(high, value))


def _score_breakout_proximity(price: float, breakout: float) -> float:
    if price >= breakout:
        return 25.0
    distance_pct = (breakout - price) / breakout
    if distance_pct > 0.02:
        return 0.0
    return round(25.0 * (1.0 - distance_pct / 0.02), 2)


def _score_volume(volume_ratio: float | None) -> float:
    # Spec (CODEX_CONTEXT.md): max 15; unknown volume reduces confidence, never auto-rejects.
    if volume_ratio is None:
        return 7.5
    if volume_ratio >= 1.5:
        return 15.0
    if volume_ratio >= 1.0:
        return 10.0
    return 0.0


def _score_risk_reward(entry: float, t1: float, sl: float) -> float:
    risk = entry - sl
    reward = t1 - entry
    if risk <= 0 or reward <= 0:
        return 0.0
    rr = reward / risk
    return round(10.0 * _clamp(rr / 2.0), 2)


def score_breakout(inputs: BreakoutScoreInput) -> BreakoutScore:
    """Score a live quote against derived breakout levels."""
    levels = inputs.levels
    quote = inputs.quote

    zero = {
        "breakout_proximity": 0.0,
        "relative_strength": 0.0,
        "volume_confirmation": 0.0,
        "macro_support": 0.0,
        "risk_reward": 0.0,
        "not_extended": 0.0,
        "fakeout_risk_low": 0.0,
    }

    if quote.is_stale(inputs.now, inputs.quote_max_age_seconds):
        return BreakoutScore(
            total=0.0,
            outcome=AlertOutcome.BLOCKED_STALE_QUOTE,
            reason="stale quote",
            **zero,
        )

    if quote.price > levels.chase_limit:
        return BreakoutScore(
            total=0.0,
            outcome=AlertOutcome.DO_NOT_CHASE,
            reason="price above entry zone",
            **zero,
        )

    proximity = _score_breakout_proximity(quote.price, levels.breakout)
    relative_strength = round(20.0 * _clamp(inputs.relative_strength), 2)
    volume = _score_volume(inputs.volume_ratio)
    macro = round(15.0 * _clamp(inputs.macro_support), 2)
    risk_reward = _score_risk_reward(levels.entry_low, levels.t1, levels.sl)
    not_extended = 10.0
    fakeout_low = round(5.0 * (1.0 - _clamp(inputs.fakeout_risk)), 2)

    total = round(
        proximity
        + relative_strength
        + volume
        + macro
        + risk_reward
        + not_extended
        + fakeout_low,
        2,
    )

    # Spec thresholds: 80+ confirmed, 65-79 watch, below 65 log only.
    if total >= 80.0:
        outcome = AlertOutcome.BREAKOUT_CONFIRMED
    elif total >= 65.0:
        outcome = AlertOutcome.PRE_BREAKOUT_WATCH
    else:
        outcome = AlertOutcome.LOG_ONLY

    return BreakoutScore(
        total=total,
        outcome=outcome,
        breakout_proximity=proximity,
        relative_strength=relative_strength,
        volume_confirmation=volume,
        macro_support=macro,
        risk_reward=risk_reward,
        not_extended=not_extended,
        fakeout_risk_low=fakeout_low,
    )
