"""Honest daily-bar research: does a rule beat a random liquid pick, after costs, out of sample?

Protocol (fixed before looking at results):
  - signal on day t uses data up to t's close; buy t+1 OPEN, sell at the close H sessions later
  - cost COST_PCT round trip; only stocks with ADV20 >= 10M EGP on day t (point-in-time)
  - each day take the top K signals; baseline = average trade over ALL liquid stocks on the same days
  - periods: DESIGN 2012-2022, VALIDATE 2023-2024, HOLDOUT 2025+ (look once, at the end)
Known bias: TradingView lists only surviving symbols (delisted losers missing) -> baseline shares the bias,
so compare edge vs baseline, not raw returns.
"""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from pathlib import Path
from typing import Callable

import numpy as np
import pandas as pd

from . import config

PERIODS = {"design": ("2012-01-01", "2022-12-31"), "validate": ("2023-01-01", "2024-12-31"), "holdout": ("2025-01-01", "2099-12-31")}
MIN_ADV_EGP = 10_000_000
TOP_K = 5


@dataclass
class Panel:
    open: pd.DataFrame
    high: pd.DataFrame
    low: pd.DataFrame
    close: pd.DataFrame
    volume: pd.DataFrame


def load_panel(db: Path = config.PRICES_DB, start: str = "2010-01-01", adjusted: bool = True) -> Panel:
    """adjusted=True: dividend-adjusted bars (prices_div) so ex-dividend drops are not fake crashes.
    Falls back to split-only `prices` if the adjusted table is missing."""
    with sqlite3.connect(db) as con:
        has_div = con.execute("SELECT 1 FROM sqlite_master WHERE name = 'prices_div'").fetchone()
        table = "prices_div" if adjusted and has_div else "prices"
        df = pd.read_sql_query(
            f"SELECT replace(symbol, '.CA', '') s, substr(timestamp, 1, 10) d, open, high, low, close, volume FROM {table} "
            "WHERE symbol LIKE '%.CA' AND timestamp >= ? AND COALESCE(volume, 0) > 0 AND open > 0",
            con, params=(start,),
        )
    df = df[df["s"].map(config.tradable)].drop_duplicates(["s", "d"])
    wide = {k: df.pivot(index="d", columns="s", values=k).sort_index() for k in ("open", "high", "low", "close", "volume")}
    for w in wide.values():
        w.index = pd.to_datetime(w.index)
    return Panel(**wide)


# ── Hypotheses: each returns a score frame (higher = buy), NaN = no signal. Chosen a priori, not tuned. ──

def momentum(p: Panel) -> pd.DataFrame:
    """6-month return skipping the last week (classic cross-sectional momentum)."""
    return p.close.shift(5) / p.close.shift(125) - 1


def reversal(p: Panel) -> pd.DataFrame:
    """Biggest 5-day losers bounce (short-term reversal)."""
    return -(p.close / p.close.shift(5) - 1)


def volume_breakout(p: Panel) -> pd.DataFrame:
    """Close at a 55-day high on >= 2x the 20-day average volume; score = volume surge."""
    at_high = p.close >= p.high.rolling(55).max().shift(1)
    surge = p.volume / p.volume.rolling(20).mean().shift(1)
    return surge.where(at_high & (surge >= 2))


def low_volatility(p: Panel) -> pd.DataFrame:
    """Calmest stocks over 60 days (low-vol anomaly)."""
    return -np.log(p.close).diff().rolling(60).std()


def near_52w_high(p: Panel) -> pd.DataFrame:
    """Closeness to the 250-day high (anchoring: traders under-react near old highs)."""
    return p.close / p.high.rolling(250).max()


def limit_up_continuation(p: Panel) -> pd.DataFrame:
    """EGX daily price limits: a close >= +9.5% was capped, unmet demand spills into the next days."""
    chg = p.close / p.close.shift(1) - 1
    return chg.where(chg >= 0.095)


def quiet_accumulation(p: Panel) -> pd.DataFrame:
    """Turnover >= 3x its 60-day average while price moved < 2%: someone is buying without chasing."""
    turn = p.close * p.volume
    shock = turn / turn.rolling(60).mean().shift(1)
    move = (p.close / p.close.shift(1) - 1).abs()
    return shock.where((shock >= 3) & (move < 0.02))


def squeeze_breakout(p: Panel) -> pd.DataFrame:
    """Volatility contraction then expansion: 20d Bollinger width at a 120d low, then a close above the upper band."""
    mid, sd = p.close.rolling(20).mean(), p.close.rolling(20).std()
    width = (4 * sd / mid)
    was_tight = width.shift(1) <= width.rolling(120).min().shift(1) * 1.1
    return (p.close / (mid + 2 * sd)).where(was_tight & (p.close > mid + 2 * sd))


def gap_down_fade(p: Panel) -> pd.DataFrame:
    """Open >= 4% below the prior close on a liquid name tends to be over-reaction (panic open)."""
    gap = p.open / p.close.shift(1) - 1
    return (-gap).where(gap <= -0.04)


def sector_momentum_factory(sectors: dict[str, str]) -> Callable[[Panel], pd.DataFrame]:
    """Stock inherits its sector's 60-day equal-weight return (EGX money rotates by sector)."""
    def sector_momentum(p: Panel) -> pd.DataFrame:
        r60 = p.close / p.close.shift(60) - 1
        groups = pd.Series({s: sectors.get(s, "") for s in r60.columns})
        sec = r60.T.groupby(groups).transform("mean").T
        sec.loc[:, groups[groups == ""].index] = np.nan  # unknown sector -> no signal
        return sec
    return sector_momentum


def market_uptrend(p: Panel) -> pd.Series:
    """Regime: equal-weight universe index above its 50-day average."""
    idx = (p.close / p.close.shift(1)).mean(axis=1).fillna(1).cumprod()
    return idx > idx.rolling(50).mean()


HYPOTHESES: dict[str, Callable[[Panel], pd.DataFrame]] = {
    "momentum": momentum, "reversal": reversal, "volume_breakout": volume_breakout, "low_volatility": low_volatility,
    "near_52w_high": near_52w_high, "limit_up_continuation": limit_up_continuation,
    "quiet_accumulation": quiet_accumulation, "squeeze_breakout": squeeze_breakout, "gap_down_fade": gap_down_fade,
}


def composite(names: list[str]) -> Callable[[Panel], pd.DataFrame]:
    """Equal-weight average of cross-sectional percentile ranks — no fitted weights, hard to overfit."""
    def f(p: Panel) -> pd.DataFrame:
        ranks = [HYPOTHESES[n](p).rank(axis=1, pct=True) for n in names]
        return sum(r.fillna(0) for r in ranks).where(sum(r.notna() for r in ranks) > 0) / len(ranks)
    return f


def trade_returns(p: Panel, hold: int) -> pd.DataFrame:
    """Net % return of a trade signalled at day t: buy t+1 open, sell close of t+hold."""
    gross = p.close.shift(-hold) / p.open.shift(-1) - 1
    return gross * 100 - config.COST_PCT


def nw_t(x: pd.Series, lag: int) -> float:
    """t-stat of the mean with Newey-West (Bartlett) standard error: valid when overlapping trades correlate."""
    v = np.asarray(x.dropna(), dtype=float)
    n = len(v)
    if n < 3:
        return float("nan")
    e = v - v.mean()
    var = e @ e / n
    for k in range(1, min(lag, n - 1) + 1):
        var += 2 * (1 - k / (lag + 1)) * (e[k:] @ e[:-k]) / n
    return float(v.mean() / np.sqrt(var / n)) if var > 0 else float("nan")


def evaluate(p: Panel, name: str, hold: int = 10, top_k: int = TOP_K, regime: bool = False,
             all_days: bool = True) -> pd.DataFrame:
    """regime=True: only take signals on days the universe is in an uptrend (baseline unchanged, so it's fair).
    all_days=True: every signal day counts, t-stat is Newey-West with lag hold-1 (v3 protocol);
    False: one signal day every `hold` sessions, plain t (v1/v2 protocol)."""
    score = HYPOTHESES[name](p)
    if regime:
        score = score.where(market_uptrend(p), axis=0)
        name = f"{name}+regime"
    liquid = (p.close * p.volume).rolling(20).mean() >= MIN_ADV_EGP
    ret = trade_returns(p, hold)
    ok = liquid & ret.notna()
    score = score.where(ok)
    base = ret.where(ok)
    # top-K by score each day
    rank = score.rank(axis=1, ascending=False, method="first")
    picks = ret.where(rank <= top_k)
    rows = []
    for period, (a, b) in PERIODS.items():
        sl = slice(a, b)
        days = picks.loc[sl].index if all_days else picks.loc[sl].index[::hold]
        pk = picks.loc[days].stack().dropna()  # pandas>=2.1 stack keeps NaN slots
        bs = base.loc[days].mean(axis=1)
        daily_edge = (picks.loc[days].mean(axis=1) - bs).dropna()
        if pk.empty:
            rows.append({"hypothesis": name, "hold": hold, "period": period, "trades": 0})
            continue
        # sparse signals: edge days are not consecutive, but lag in sessions still bounds the overlap
        t = nw_t(daily_edge, hold - 1 if all_days else 0)
        rows.append({
            "hypothesis": name, "hold": hold, "period": period, "trades": int(pk.size),
            "win_rate": round(float((pk > 0).mean() * 100), 1),
            "avg_net": round(float(pk.mean()), 2),
            "baseline_net": round(float(bs.mean()), 2),
            "edge": round(float(daily_edge.mean()), 2),
            "t_stat": round(float(t), 2),
        })
    return pd.DataFrame(rows)


def run_all(p: Panel, holds: tuple[int, ...] = (5, 10, 20), regime: bool = False, all_days: bool = True,
            names: list[str] | None = None) -> pd.DataFrame:
    return pd.concat([evaluate(p, h, hold, regime=regime, all_days=all_days) for h in (names or HYPOTHESES) for hold in holds],
                     ignore_index=True)


def breakout52_intersection(p: Panel) -> pd.DataFrame:
    """Step-2 variant b (declared before running): close >= 97% of the 250d high AND volume >= 2x its 20d avg."""
    near = p.close >= 0.97 * p.high.rolling(250).max()
    surge = p.volume / p.volume.rolling(20).mean().shift(1)
    return surge.where(near & (surge >= 2))


HYPOTHESES["breakout52_blend"] = composite(["near_52w_high", "volume_breakout"])
HYPOTHESES["breakout52_intersection"] = breakout52_intersection


def passes(r: pd.DataFrame) -> pd.DataFrame:
    """Pre-registered bar (~27 base tests, so stricter than t>2 to avoid lucky winners):
    design edge>0 & t>=2.5, validate edge>0 & t>=2, validate avg_net>0."""
    d = r[r.period == "design"].set_index(["hypothesis", "hold"])
    v = r[r.period == "validate"].set_index(["hypothesis", "hold"])
    ok = (d.edge > 0) & (d.t_stat >= 2.5) & (v.edge > 0) & (v.t_stat >= 2) & (v.avg_net > 0)
    return pd.concat({"design": d, "validate": v}, axis=1)[ok.reindex(d.index, fill_value=False)]
