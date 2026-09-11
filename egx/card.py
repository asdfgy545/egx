"""Human-readable Telegram texts: morning card, close summary, failure alert."""

from __future__ import annotations

import os
from datetime import date, timedelta

import pandas as pd

from . import config, ledger, sizing

LIVE_SOURCE = "VOLUME_BREAKOUT_5D"


def _stats() -> dict[str, str]:
    """One-line track record per source from the dividend-adjusted research tables (v4: validate 2023-24, holdout 2025+)."""
    out: dict[str, str] = {}
    vb = config.ROOT / "research" / "v4_divadj_volume_breakout.csv"
    if vb.exists():
        t = pd.read_csv(vb).query("hypothesis == 'volume_breakout'").set_index("period")
        out[LIVE_SOURCE] = (f"2023-24 {t.at['validate', 'edge']:+.2f}%/trade vs market (t {t.at['validate', 't_stat']:.1f}), "
                            f"2025-26 {t.at['holdout', 'edge']:+.2f}% (t {t.at['holdout', 't_stat']:.1f}) · win {t.at['holdout', 'win_rate']:.0f}%")
    pf = config.ROOT / "research" / "v4_divadj_patterns.csv"
    if pf.exists():
        d = pd.read_csv(pf)
        for pat, g in d.groupby("pattern"):
            g = g.set_index("period")
            out["PAT:" + pat.replace(" & ", "&")] = (
                f"2023-24 {g.at['validate', 'excess']:+.2f}% (t {g.at['validate', 't']:.1f}), "
                f"2025-26 {g.at['holdout', 'excess']:+.2f}% (t {g.at['holdout', 't']:.1f}) · win {g.at['holdout', 'win_rate']:.0f}%")
    return out


def _holidays() -> set[date]:
    """Egyptian public holidays (holidays.EG). The government sometimes MOVES holidays to Thu/Sun, which no calendar
    knows in advance -> the exit date on the card is an estimate. Ledger exits count real sessions, so they are exact."""
    try:
        import holidays

        return set(holidays.EG(years=range(date.today().year, date.today().year + 2)))
    except Exception:
        return set()


def exit_day(start: date, sessions: int = 5, closed: set[date] | None = None) -> date:
    """Close of the Nth session counting today; EGX trades Sun-Thu, minus known holidays."""
    closed = _holidays() if closed is None else closed
    d, n = start, 1
    while n < sessions:
        d += timedelta(days=1)
        if d.weekday() not in (4, 5) and d not in closed:  # Fri, Sat, holidays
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
    # Q5: agreement count did not predict excess -> rank by live rule first, then volume surge only
    ranked = sorted(by_sym.values(), key=lambda r: (not r["live"], -r.get("volume_surge", 0)))
    for r in ranked:
        r["price"], r["sector"] = r.get("close") or 0.0, sectors.get(r["symbol"], "")
    open_rows = con.execute("SELECT DISTINCT symbol FROM signals WHERE kind='rule' AND status='OPEN'").fetchall()
    open_syms = {x[0] for x in open_rows}
    open_secs: dict[str, int] = {}
    for s in open_syms:
        open_secs[sectors.get(s, "?")] = open_secs.get(sectors.get(s, "?"), 0) + 1
    rows = sizing.allocate(ranked, capital or 100_000, open_syms, open_secs)

    ex = exit_day(today)
    lines = [f"📊 EGX signals {today:%a %d %b} — buy at the 10:00 OPEN, sell at the close of {ex:%a %d %b} (≈ if a holiday moves)",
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
    lines.append("Sizing: equal EGP per position (capital/5). Backtest worst drawdowns were 22–33%: size your capital for that.")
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
