"""Refinement tests for volume_breakout, exactly as pre-registered in research/PREREG_2026-09-11.md."""

from __future__ import annotations

import numpy as np
import pandas as pd

from . import config, research

DESIGN, VALIDATE = research.PERIODS["design"], research.PERIODS["validate"]


def atr14(p: research.Panel) -> pd.DataFrame:
    tr = pd.concat([p.high - p.low, (p.high - p.close.shift()).abs(), (p.low - p.close.shift()).abs()]).groupby(level=0).max()
    return tr.rolling(14).mean()


def events(p: research.Panel, top_k: int = research.TOP_K) -> pd.DataFrame:
    """The live rule's signal days: top-K volume breakouts among liquid names (same as research.evaluate)."""
    score = research.volume_breakout(p)
    adv = (p.close * p.volume).rolling(20).mean()
    score = score.where(adv >= research.MIN_ADV_EGP)
    rank = score.rank(axis=1, ascending=False, method="first")
    ev = rank.where(rank <= top_k).stack().dropna().reset_index()  # pandas>=2.1 stack keeps NaN slots
    ev.columns = ["date", "symbol", "rank"]
    ev["adv"] = [adv.at[d, s] for d, s in zip(ev.date, ev.symbol)]
    return ev


def simulate(p: research.Panel, ev: pd.DataFrame, exit_rule: str) -> pd.Series:
    """Net % return per event. Entry = next open. Daily bars: stop and target on the same bar -> stop first."""
    atr = atr14(p)
    idx = {d: i for i, d in enumerate(p.close.index)}
    o, h, l, c = (x.to_numpy() for x in (p.open, p.high, p.low, p.close))
    col = {s: j for j, s in enumerate(p.close.columns)}
    out = []
    for d, s in zip(ev.date, ev.symbol):
        i, j = idx[d], col[s]
        a = atr.iat[i, j]
        if i + 1 >= len(o) or np.isnan(o[i + 1, j]) or np.isnan(a):
            out.append(np.nan)
            continue
        entry = o[i + 1, j]
        horizon = 5 if exit_rule == "E0" else 10
        last = min(i + horizon, len(c) - 1)
        if last - i < horizon:  # not enough future bars -> no trade (no look-ahead fill)
            out.append(np.nan)
            continue
        px = c[last, j]
        if exit_rule == "E1":
            peak = entry
            for k in range(i + 1, last + 1):
                stop = peak - 2 * a
                if l[k, j] <= stop:
                    px = min(stop, o[k, j]) if k > i + 1 else stop  # gap through the stop fills at the open
                    break
                peak = max(peak, c[k, j])
        elif exit_rule == "E2":
            t1, sl = entry + 2 * a, entry - 1.5 * a
            for k in range(i + 1, last + 1):
                if l[k, j] <= sl:
                    px = min(sl, o[k, j]) if k > i + 1 else sl
                    break
                if h[k, j] >= t1:
                    px = max(t1, o[k, j]) if k > i + 1 else t1
                    break
        out.append((px / entry - 1) * 100 - config.COST_PCT)
    return pd.Series(out, index=ev.index)


def _t(x: pd.Series) -> float:
    x = x.dropna()
    return float(x.mean() / (x.std(ddof=1) / np.sqrt(len(x)))) if len(x) > 2 and x.std() > 0 else float("nan")


def _period(ev: pd.DataFrame, span: tuple[str, str]) -> pd.Series:
    return (ev.date >= span[0]) & (ev.date <= span[1])


def q1_exits(p: research.Panel) -> pd.DataFrame:
    ev = events(p)
    r = {e: simulate(p, ev, e) for e in ("E0", "E1", "E2")}
    rows = []
    for name, span in (("design", DESIGN), ("validate", VALIDATE)):
        m = _period(ev, span)
        for e in ("E0", "E1", "E2"):
            diff = (r[e] - r["E0"])[m]
            rows.append({"question": "Q1", "variant": e, "period": name, "trades": int(r[e][m].notna().sum()),
                         "avg_net": round(float(r[e][m].mean()), 2), "win_rate": round(float((r[e][m] > 0).mean() * 100), 1),
                         "improvement_vs_E0": round(float(diff.mean()), 2), "paired_t": round(_t(diff), 2)})
    return pd.DataFrame(rows)


def q2_tiers(p: research.Panel) -> pd.DataFrame:
    """Edge vs a random pick from the SAME tier, using research.evaluate's machinery with a tier mask."""
    adv = (p.close * p.volume).rolling(20).mean()
    rows = []
    for tier, lo, hi in (("L_hi", 50e6, np.inf), ("L_lo", 10e6, 50e6)):
        mask = (adv >= lo) & (adv < hi)
        score = research.volume_breakout(p).where(mask)
        ret = research.trade_returns(p, 5)
        base = ret.where(mask & ret.notna())
        picks = ret.where(score.rank(axis=1, ascending=False, method="first") <= research.TOP_K)
        for name, span in (("design", DESIGN), ("validate", VALIDATE)):
            sl = slice(*span)
            pk = picks.loc[sl].stack().dropna()
            edge = (picks.loc[sl].mean(axis=1) - base.loc[sl].mean(axis=1)).dropna()
            rows.append({"question": "Q2", "variant": tier, "period": name, "trades": int(pk.size),
                         "avg_net": round(float(pk.mean()), 2), "win_rate": round(float((pk > 0).mean() * 100), 1),
                         "edge_vs_same_tier": round(float(edge.mean()), 2), "nw_t": round(research.nw_t(edge, 4), 2)})
    return pd.DataFrame(rows)


def q3_gap(p: research.Panel) -> pd.DataFrame:
    ev = events(p)
    r = simulate(p, ev, "E0")
    gap = np.array([p.open.shift(-1).at[d, s] / p.close.at[d, s] - 1 for d, s in zip(ev.date, ev.symbol)])
    skip = pd.Series(gap > 0.03, index=ev.index)
    rows = []
    for name, span in (("design", DESIGN), ("validate", VALIDATE)):
        m = _period(ev, span)
        kept, removed = r[m & ~skip].dropna(), r[m & skip].dropna()
        # improvement of the filtered rule over the base = what the removed trades were costing
        welch = (kept.mean() - removed.mean()) / np.sqrt(kept.var(ddof=1) / len(kept) + removed.var(ddof=1) / len(removed)) \
            if len(removed) > 2 else float("nan")
        rows.append({"question": "Q3", "variant": "G3", "period": name, "trades_kept": len(kept), "trades_skipped": len(removed),
                     "avg_net_kept": round(float(kept.mean()), 2), "avg_net_skipped": round(float(removed.mean()), 2),
                     "avg_net_all": round(float(r[m].dropna().mean()), 2),
                     "improvement": round(float(kept.mean() - r[m].dropna().mean()), 2), "welch_t": round(float(welch), 2)})
    return pd.DataFrame(rows)
