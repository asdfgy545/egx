"""Pattern discovery with multiple-testing control (research/PREREG_DISCOVERY_2026-09-11.md).

Every feature is a boolean frame (dates x symbols) computed only from data up to day t's close.
"""

from __future__ import annotations

from itertools import combinations
from math import erf, sqrt

import numpy as np
import pandas as pd

from . import research

HOLD = 5
MIN_DESIGN_TRADES = 150


def features(p: research.Panel) -> dict[str, pd.DataFrame]:
    c, o, h, l, v = p.close, p.open, p.high, p.low, p.volume
    ret1 = c / c.shift(1) - 1
    sma20, sma50, sma200 = (c.rolling(n).mean() for n in (20, 50, 200))
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()]).groupby(level=0).max()
    atr = tr.rolling(14).mean()
    surge = v / v.rolling(20).mean().shift(1)
    rng = (h - l).replace(0, np.nan)
    body = (c - o).abs()
    pos_in_range = (c - l) / rng
    ret20, ret60 = c / c.shift(20) - 1, c / c.shift(60) - 1
    mkt = (c / c.shift(1)).mean(axis=1).fillna(1).cumprod()  # equal-weight universe index
    mkt_up = mkt > mkt.rolling(50).mean()
    breadth = (c > sma50).sum(axis=1) / c.notna().sum(axis=1)
    mkt_ret5 = mkt / mkt.shift(5) - 1
    mkt_ret20 = mkt / mkt.shift(20) - 1
    bbw = 4 * c.rolling(20).std() / sma20
    dates = pd.Series(c.index, index=c.index)
    month_end = dates.groupby(dates.dt.to_period("M")).transform(lambda s: s.rank(ascending=False) <= 3)
    month_start = dates.groupby(dates.dt.to_period("M")).transform(lambda s: s.rank() <= 3)

    def row(mask: pd.Series) -> pd.DataFrame:  # market-level condition broadcast to all stocks
        return pd.DataFrame(np.repeat(mask.to_numpy()[:, None], c.shape[1], axis=1), index=c.index, columns=c.columns)

    f = {
        # trend
        "above_sma50": c > sma50,
        "above_sma200": c > sma200,
        "golden_trend": sma50 > sma200,
        "ret60_top20pct": ret60.rank(axis=1, pct=True) >= 0.8,
        "ret20_bottom20pct": ret20.rank(axis=1, pct=True) <= 0.2,
        "rs_beats_market20": ret20.sub(mkt_ret20, axis=0) > 0,
        # position
        "at_20d_high": c >= h.rolling(20).max().shift(1),
        "at_55d_high": c >= h.rolling(55).max().shift(1),
        "near_250d_high": c >= 0.97 * h.rolling(250).max(),
        "at_20d_low": c <= l.rolling(20).min().shift(1),
        "strong_close": pos_in_range >= 0.8,
        "weak_close": pos_in_range <= 0.2,
        # volume
        "vol_2x": surge >= 2,
        "vol_3x": surge >= 3,
        "vol_dryup": surge <= 0.5,
        "turnover_top20pct": (c * v).rank(axis=1, pct=True) >= 0.8,
        # volatility
        "atr_pct_low20pct": (atr / c).rank(axis=1, pct=True) <= 0.2,
        "bb_squeeze": bbw <= bbw.rolling(120).min() * 1.1,
        "range_expansion": (h - l) >= 2 * atr.shift(1),
        # candles
        "bull_engulf": (c > o) & (c.shift(1) < o.shift(1)) & (c >= o.shift(1)) & (o <= c.shift(1)),
        "hammer": ((np.minimum(o, c) - l) >= 2 * body) & (pos_in_range >= 0.6),
        "inside_day": (h < h.shift(1)) & (l > l.shift(1)),
        "gap_up_2pct": o >= c.shift(1) * 1.02,
        "gap_down_2pct": o <= c.shift(1) * 0.98,
        "up_3_days": (ret1 > 0) & (ret1.shift(1) > 0) & (ret1.shift(2) > 0),
        "down_3_days": (ret1 < 0) & (ret1.shift(1) < 0) & (ret1.shift(2) < 0),
        # big moves
        "day_up_5pct": ret1 >= 0.05,
        "day_down_5pct": ret1 <= -0.05,
        "limit_up": ret1 >= 0.095,
        # market regime
        "market_uptrend": row(mkt_up),
        "breadth_over_60": row(breadth > 0.6),
        "market_selloff_5d": row(mkt_ret5 < -0.03),
        # calendar
        "month_end_3d": row(month_end.astype(bool)),
        "month_start_3d": row(month_start.astype(bool)),
        "sunday": row(pd.Series(c.index.dayofweek == 6, index=c.index)),
        "thursday": row(pd.Series(c.index.dayofweek == 3, index=c.index)),
    }
    return {k: m.fillna(False).astype(bool) for k, m in f.items()}


# Significant (t >= 2) in design, validate AND the one-time holdout (research/discovery_final.csv).
# Paper rules in the live ledger; they replace nothing until live data says so.
PAPER_PATTERNS: list[tuple[str, ...]] = [
    ("vol_2x", "day_up_5pct"),
    ("at_20d_high", "range_expansion"),
    ("vol_3x", "range_expansion"),
    ("vol_3x", "day_up_5pct"),
    ("at_20d_high", "vol_2x"),
    # ("day_up_5pct", "thursday") dropped 2026-09-11: holdout t 3.65 -> 0.81 on dividend-adjusted data (calendar luck)
]
MAX_PER_PATTERN = 5  # cap per day, ranked by volume surge


def today_signals(p: research.Panel, patterns: list[tuple[str, ...]] = PAPER_PATTERNS) -> list[dict]:
    """Stocks meeting each paper pattern on the LAST day (same features as the scan), liquid only."""
    feats = features(p)
    last = p.close.index[-1]
    liquid = ((p.close * p.volume).rolling(20).mean() >= research.MIN_ADV_EGP).loc[last]
    surge = (p.volume / p.volume.rolling(20).mean().shift(1)).loc[last]
    tr = pd.concat([p.high - p.low, (p.high - p.close.shift()).abs(), (p.low - p.close.shift()).abs()]).groupby(level=0).max()
    atr = tr.rolling(14).mean().loc[last]
    adv = (p.close * p.volume).rolling(20).mean().loc[last]
    close = p.close.loc[last]
    out = []
    for pat in patterns:
        m = liquid.copy()
        for k in pat:
            m &= feats[k].loc[last]
        for s in surge[m[m].index].sort_values(ascending=False).head(MAX_PER_PATTERN).index:
            out.append({"symbol": s, "source": "PAT:" + "&".join(pat), "signal_date": f"{last:%Y-%m-%d}",
                        "volume_surge": round(float(surge[s]), 2), "atr14": round(float(atr[s]), 4),
                        "adv_egp": round(float(adv[s])), "close": float(close[s])})
    return out


def _p_one_sided(t: float) -> float:
    return 1.0 if np.isnan(t) else 0.5 * (1 - erf(t / sqrt(2)))


def scan(p: research.Panel, span: tuple[str, str], feats: dict[str, pd.DataFrame] | None = None,
         patterns: list[tuple[str, ...]] | None = None, min_trades: int = 1) -> pd.DataFrame:
    """Evaluate patterns (tuples of feature names, ANDed) on one period."""
    feats = feats or features(p)
    liquid = (p.close * p.volume).rolling(20).mean() >= research.MIN_ADV_EGP
    ret = research.trade_returns(p, HOLD).where(liquid)
    sl = slice(*span)
    ret = ret.loc[sl]
    excess = ret.sub(ret.mean(axis=1), axis=0)
    fs = {k: m.loc[sl] & ret.notna() for k, m in feats.items()}
    patterns = patterns or [(k,) for k in fs] + list(combinations(fs, 2))
    rows = []
    for pat in patterns:
        m = fs[pat[0]]
        for k in pat[1:]:
            m = m & fs[k]
        n = int(m.to_numpy().sum())
        if n < min_trades:
            continue
        daily = excess.where(m).mean(axis=1).dropna()
        t = research.nw_t(daily, HOLD - 1)
        rows.append({"pattern": " & ".join(pat), "trades": n, "days": len(daily),
                     "excess": round(float(daily.mean()), 3), "net": round(float(ret.where(m).stack().dropna().mean()), 3),
                     "win_rate": round(float((ret.where(m).stack().dropna() > 0).mean() * 100), 1),
                     "t": round(t, 2), "p": _p_one_sided(t)})
    return pd.DataFrame(rows)


def benjamini_hochberg(pvals: pd.Series, q: float = 0.05) -> pd.Series:
    """True where the hypothesis survives FDR control at level q."""
    n = len(pvals)
    order = pvals.sort_values()
    thresh = q * np.arange(1, n + 1) / n
    passed = order.to_numpy() <= thresh
    k = np.max(np.nonzero(passed)[0]) + 1 if passed.any() else 0
    keep = pd.Series(False, index=pvals.index)
    keep.loc[order.index[:k]] = True
    return keep
