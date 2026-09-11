"""
Shared setup classifier for Alpha-EGX trading signals.

Accepts a list of factor strings and returns a setup category.
Used by both breakout_watcher and signal_listener to avoid duplication.
"""

from __future__ import annotations


def classify_setup(factors: list[str]) -> str:
    """
    Classify a trading setup from a list of factor strings.

    Hierarchy (checked in order):
      MACD_STRONG     — MACD_BULLISH + VOLUME_SPIKE_HIGH + STRONG_TREND
      MACD_VOLUME     — MACD_BULLISH + VOLUME_SPIKE_HIGH
      MACD_TREND      — MACD_BULLISH + STRONG_TREND
      MACD_BASIC      — MACD_BULLISH only
      OVERSOLD_BOUNCE — RSI_OVERSOLD
      TREND_FOLLOW    — STRONG_TREND only
      VOLUME_ONLY     — VOLUME_SPIKE_HIGH only
      LOW_RISK_SCALP  — TIGHT_SL + QUICK_T1
      OTHER           — none of the above
    """
    factors_set = set(factors)

    has_macd = "MACD_BULLISH" in factors_set
    has_volume = "VOLUME_SPIKE_HIGH" in factors_set
    has_strong_trend = "STRONG_TREND" in factors_set
    has_oversold = "RSI_OVERSOLD" in factors_set
    has_tight_sl = "TIGHT_SL" in factors_set
    has_quick_t1 = "QUICK_T1" in factors_set

    if has_macd and has_volume and has_strong_trend:
        return "MACD_STRONG"
    if has_macd and has_volume:
        return "MACD_VOLUME"
    if has_macd and has_strong_trend:
        return "MACD_TREND"
    if has_macd:
        return "MACD_BASIC"
    if has_oversold:
        return "OVERSOLD_BOUNCE"
    if has_strong_trend:
        return "TREND_FOLLOW"
    if has_volume:
        return "VOLUME_ONLY"
    if has_tight_sl and has_quick_t1:
        return "LOW_RISK_SCALP"
    return "OTHER"
