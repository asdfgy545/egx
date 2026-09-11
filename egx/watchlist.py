"""Pre-session lists from daily bars.

1) volume_breakout_signals(): THE trading rule (research v3, passed design+validate, holdout positive):
   close at a 55-day high on >= 2x 20-day volume, ADV20 >= 10M EGP, top 5 by volume surge.
   Buy next session's OPEN, exit at the close of the 5th session, -3*ATR14 disaster stop.
2) build(): intraday watcher watchlist (separate, measured-only experiment), stated defaults:
  universe : ADV20 >= 10M EGP, >= 60 sessions, bars current to the last session
  setup    : close > SMA50 and close within 3% below the 55-session high
  levels   : breakout = 55-session high; SL = breakout - 1.5*ATR14; T1 = +2*ATR14; T2 = +3*ATR14
  rank     : 20-session return percentile vs the whole universe (= relative_strength 0..1), top 25
"""

from __future__ import annotations

import json
import sqlite3
from pathlib import Path

import pandas as pd

from . import config

MIN_ADV_EGP = 10_000_000
NEAR_HIGH_PCT = 0.03
TOP_N = 25


def _load(db: Path) -> pd.DataFrame:
    with sqlite3.connect(db) as con:
        df = pd.read_sql_query(
            "SELECT replace(symbol, '.CA', '') AS symbol, substr(timestamp, 1, 10) AS d, open, high, low, close, volume "
            "FROM prices WHERE symbol LIKE '%.CA' AND timestamp >= date('now', '-200 days') AND COALESCE(volume, 1) > 0",
            con,
        )
    df = df[df["symbol"].map(config.tradable)]
    return df.drop_duplicates(["symbol", "d"]).sort_values(["symbol", "d"])


def _features(g: pd.DataFrame) -> dict | None:
    if len(g) < 60:
        return None
    c, h, l = g["close"], g["high"], g["low"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    last = g.iloc[-1]
    return {
        "symbol": last["symbol"],
        "last_date": last["d"],
        "close": float(last["close"]),
        "high55": float(h.tail(55).max()),
        "sma50": float(c.tail(50).mean()),
        "atr14": float(tr.tail(14).mean()),
        "ret20": float(last["close"] / c.iloc[-21] - 1),
        "adv_egp": float((c * g["volume"]).tail(20).mean()),
        "avg_volume_20d": float(g["volume"].tail(20).mean()),
    }


def build(db: Path = config.PRICES_DB, sectors: dict[str, str] | None = None) -> list[dict]:
    df = _load(db)
    last_session = df["d"].max()
    feats = pd.DataFrame([f for _, g in df.groupby("symbol") if (f := _features(g))])
    feats = feats[feats["last_date"] == last_session]
    feats["relative_strength"] = feats["ret20"].rank(pct=True).round(3)  # vs full universe, before filtering
    pick = feats[
        (feats["adv_egp"] >= MIN_ADV_EGP)
        & (feats["close"] > feats["sma50"])
        & (feats["close"] >= feats["high55"] * (1 - NEAR_HIGH_PCT))
        & (feats["atr14"] > 0)
    ].sort_values("relative_strength", ascending=False).head(TOP_N)
    rows = []
    for f in pick.to_dict("records"):
        b, atr = f["high55"], f["atr14"]
        rows.append({
            "symbol": f["symbol"],
            "entry": round(b, 4),
            "breakout_level": round(b, 4),
            "sl": round(b - 1.5 * atr, 4),
            "t1": round(b + 2 * atr, 4),
            "t2": round(b + 3 * atr, 4),
            "relative_strength": f["relative_strength"],
            "avg_volume_20d": round(f["avg_volume_20d"]),
            "adv_egp": round(f["adv_egp"]),
            "sector": (sectors or {}).get(f["symbol"], ""),
            "signal_labels": ["NEAR_55D_HIGH", "ABOVE_SMA50"],
            "prev_close": f["close"],
            "last_session": last_session,
        })
    return rows


def volume_breakout_signals(db: Path = config.PRICES_DB, top_k: int = 5) -> list[dict]:
    """The research-validated rule, computed with the SAME function the backtest used (research.volume_breakout)."""
    from . import research

    start = (pd.Timestamp.now() - pd.Timedelta(days=400)).strftime("%Y-%m-%d")
    p = research.load_panel(db, start=start)
    score = research.volume_breakout(p)
    liquid = (p.close * p.volume).rolling(20).mean() >= research.MIN_ADV_EGP
    last = p.close.index[-1]
    today = score.loc[last].where(liquid.loc[last]).dropna().sort_values(ascending=False).head(top_k)
    tr = pd.concat([p.high - p.low, (p.high - p.close.shift()).abs(), (p.low - p.close.shift()).abs()]).groupby(level=0).max()
    atr = tr.rolling(14).mean().loc[last]
    return [{
        "symbol": s, "signal_date": f"{last:%Y-%m-%d}", "volume_surge": round(float(v), 2),
        "close": float(p.close.at[last, s]), "atr14": round(float(atr[s]), 4),
        "adv_egp": round(float((p.close[s] * p.volume[s]).tail(20).mean())),
    } for s, v in today.items()]


def write_signals(rows: list[dict], date: str) -> Path:
    path = config.DATA_DIR / "signals" / f"volume_breakout_{date}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    return path


def write(rows: list[dict], date: str) -> Path:
    path = config.DATA_DIR / "watchlist" / f"watchlist_{date}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"date": date, "rules": __doc__, "candidates": rows}, ensure_ascii=False, indent=2), encoding="utf-8")
    return path
