"""Human-readable Telegram texts: morning card, close summary, failure alert."""

from __future__ import annotations

import os
from datetime import date, timedelta

import pandas as pd

from . import config, ledger, sizing

LIVE_SOURCE = "VOLUME_BREAKOUT_5D"


def _stats() -> dict[str, str]:
    """One-line track record per source from the saved research tables (validate 2023-24 and holdout 2025+)."""
    out = {LIVE_SOURCE: "2023-24 +2.27%/trade vs market (t 2.46), 2025-26 +1.10% · win ~50%"}
    f = config.ROOT / "research" / "discovery_final.csv"
    if f.exists():
        for r in pd.read_csv(f).itertuples():
            key = "PAT:" + r.pattern.replace(" & ", "&")
            out[key] = f"2023-24 {r.excess_v:+.2f}% (t {r.t_v:.1f}), 2025-26 {r.excess_h:+.2f}% (t {r.t_h:.1f}) · win {r.win_rate_h:.0f}%"
    return out


def exit_day(start: date, sessions: int = 5) -> date:
    """Close of the Nth session counting today; EGX trades Sun-Thu (holidays not modelled)."""
    d, n = start, 1
    while n < sessions:
        d += timedelta(days=1)
        if d.weekday() not in (4, 5):  # Fri, Sat
            n += 1
    return d


def morning(vb: list[dict], pats: list[dict], sectors: dict[str, str], today: date, con) -> str:
    capital = float(os.environ.get("EGX_CAPITAL", "0") or 0)
    stats = _stats()
    by_sym: dict[str, dict] = {}
    for s in vb:
        by_sym[s["symbol"]] = dict(s, sources=[LIVE_SOURCE], live=True)
    for s in pats:
        row = by_sym.setdefault(s["symbol"], dict(s, sources=[], live=False))
        row["sources"].append(s["source"])
    ranked = sorted(by_sym.values(), key=lambda r: (not r["live"], -len(r["sources"]), -r.get("volume_surge", 0)))
    for r in ranked:
        r["price"], r["sector"] = r.get("close") or 0.0, sectors.get(r["symbol"], "")
    open_rows = con.execute("SELECT DISTINCT symbol FROM signals WHERE kind='rule' AND status='OPEN'").fetchall()
    open_syms = {x[0] for x in open_rows}
    open_secs: dict[str, int] = {}
    for s in open_syms:
        open_secs[sectors.get(s, "?")] = open_secs.get(sectors.get(s, "?"), 0) + 1
    rows = sizing.allocate(ranked, capital or 100_000, open_syms, open_secs)

    ex = exit_day(today)
    lines = [f"📊 EGX signals {today:%a %d %b} — buy at the 10:00 OPEN, sell at the close of {ex:%a %d %b}",
             f"Open positions: {len(open_syms)}/{sizing.MAX_OPEN}" + ("" if capital else " · set EGX_CAPITAL in .env for EGP sizes"), ""]
    if not rows:
        lines.append("No signals today.")
    for r in rows:
        tag = "🟢 LIVE RULE" if r["live"] else "🧪 paper"
        head = f"{tag} {r['symbol']}  ({r['sector'] or '?'})  ~{r['price']:.2f}  vol x{r.get('volume_surge', 0)}"
        lines.append(head)
        lines.append(f"   patterns: {len(r['sources'])} — " + ", ".join(x.replace('PAT:', '') for x in r["sources"]))
        lines.append(f"   history: {stats.get(r['sources'][0], 'n/a')}")
        stop = r["price"] - sizing.STOP_ATR * r["atr14"]
        if r["skip"]:
            lines.append(f"   ⏭ skip: {r['skip']}")
        elif capital:
            lines.append(f"   size: {r['shares']} shares ≈ {r['egp']:,.0f} EGP ({r['binding']}) · disaster stop ≈ {stop:.2f}")
        else:
            lines.append(f"   disaster stop ≈ {stop:.2f} (−{sizing.STOP_ATR:.0f} ATR)")
        lines.append("")
    lines.append("Paper = measured, not proven live. Win rates ~50%: the edge is bigger winners, not accuracy.")
    return "\n".join(lines)


def close_summary(con, today: str) -> str:
    entered = con.execute("SELECT source, symbol, entry FROM signals WHERE kind='rule' AND substr(signal_time,1,10)=?", (today,)).fetchall()
    exited = con.execute(
        f"SELECT source, symbol, status, ret_pct FROM signals WHERE kind='rule' AND substr(exit_date,1,10)=? "
        f"AND status IN ({','.join(repr(s) for s in ledger.CLOSED)})", (today,)).fetchall()
    n_open = con.execute("SELECT COUNT(DISTINCT symbol) FROM signals WHERE kind='rule' AND status='OPEN'").fetchone()[0]
    lines = [f"🔔 EGX close {today}", f"Entered today: {len(entered)} · exited: {len(exited)} · open symbols: {n_open}"]
    for s, sym, e in entered:
        lines.append(f"  + {sym} @ {e:.2f}  [{s.replace('PAT:', '')}]")
    for s, sym, st, ret in exited:
        net = (ret or 0) - config.COST_PCT
        lines.append(f"  − {sym} {st} {net:+.2f}% net  [{s.replace('PAT:', '')}]")
    return "\n".join(lines)


def scoreboard(con) -> str:
    rows = [r for r in ledger.report(con) if r["grp"].startswith("rule:")]
    lines = ["📈 Weekly scoreboard (live paper trades, net of costs)"]
    for r in rows:
        lines.append(f"{r['grp'][5:].replace('PAT:', '')}: {r['n']} trades · closed {r['decided'] or 0} · "
                     f"win {r['win_rate'] if r['win_rate'] is not None else '-'}% · avg net {r['avg_net'] if r['avg_net'] is not None else '-'}%")
    return "\n".join(lines) if rows else "📈 Weekly scoreboard: no closed rule trades yet."
