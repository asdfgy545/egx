"""CLI: python -m egx.run {fetch-bot,import-bot,resolve,report}"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime, timedelta, timezone
from pathlib import Path

from . import bot, card, config, egxbot, ledger, notify, prices, tv, watchlist
from .breakout.cairo_time import CAIRO


def _import_json(path: Path) -> list[dict]:
    """Old bot_signals_{date}.json files (aa/alpha_egx_v8/data/bot_signals)."""
    out = []
    for s in json.loads(path.read_text(encoding="utf-8")):
        t = datetime.fromisoformat(s["extracted_at"])
        out.append({
            "kind": "bot", "source": s.get("source"), "symbol": s["symbol"],
            "signal_time": (t if t.tzinfo else t.replace(tzinfo=CAIRO)).isoformat(),
            "entry": s["entry"], "t1": s.get("t1"), "t2": s.get("t2"), "sl": s.get("sl"),
            "setup": s.get("setup"), "raw": s,
        })
    return out


def _backup_ledger(con) -> Path:
    """Consistent copy of the ledger (the one irreplaceable file) to OneDrive; prices are re-downloadable."""
    import sqlite3

    dest_dir = Path(os.environ.get("EGX_BACKUP_DIR") or Path(os.environ.get("OneDrive", Path.home() / "OneDrive")) / "egx-backup")
    dest_dir.mkdir(parents=True, exist_ok=True)
    dest = dest_dir / f"ledger_{_today()}.db"
    with sqlite3.connect(dest) as out:
        con.backup(out)
    return dest


def _latest_sectors() -> dict[str, str]:
    """Sector per symbol from the newest end-of-day fundamentals file, else the newest raw snapshot."""
    fund = sorted((config.DATA_DIR / "fundamentals").glob("*.json"))
    if fund:
        return {s: (v.get("sector") or "") for s, v in json.loads(fund[-1].read_text(encoding="utf-8")).items()}
    snap = sorted((config.DATA_DIR / "quotes").glob("*.jsonl"))
    return {r["symbol"]: r.get("sector") or "" for r in json.loads(snap[-1].read_text(encoding="utf-8").splitlines()[-1])["rows"]} if snap else {}


def flow_universe(min_value_egp: float = 10_000_000) -> dict[str, float]:
    """Stocks that traded >= 10M EGP in the last snapshot (liquid set for intraday + flow collection)."""
    q = json.loads(egxbot.LIVE_QUOTES.read_text(encoding="utf-8"))["quotes"] if egxbot.LIVE_QUOTES.exists() else []
    return {x["symbol"]: (x.get("volume") or 0) * (x.get("price") or 0) for x in q
            if config.tradable(x["symbol"]) and (x.get("volume") or 0) * (x.get("price") or 0) >= min_value_egp}


def _today() -> str:
    return datetime.now(CAIRO).strftime("%Y-%m-%d")


def _pre(con) -> None:
    exp = egxbot.token_expiry()
    if exp is None or (exp - datetime.now(exp.tzinfo)).days < 2:
        msg = f"⚠️ EGXBot login expires {exp:%a %d %b %H:%M} UTC" if exp else "⚠️ EGXBot login missing"
        print(msg)
        notify.send(msg + " — on the laptop run: uv run python -m egx.run egxbot-login")
    n, _ = egxbot.snapshot()  # fresh symbol list + sectors
    rows = json.loads(egxbot.LIVE_QUOTES.read_text(encoding="utf-8"))["quotes"]
    syms = [q["symbol"] for q in rows]
    got = tv.update_daily(syms, bars=30)
    print(f"daily bars: {sum(1 for v in got.values() if v)}/{len(syms)} symbols refreshed")
    gaps = [s for s, n in got.items() if not n and config.tradable(s)]  # TradingView doesn't carry these
    if gaps:
        filled = egxbot.update_history(gaps)
        print(f"EGXBot filled {sum(1 for v in filled.values() if v)}/{len(gaps)} symbols TradingView lacks")
    sectors = {r["symbol"]: r.get("sector") or "" for r in json.loads(
        (egxbot.SNAPSHOT_DIR / f"{datetime.now(timezone.utc):%Y-%m-%d}.jsonl").read_text(encoding="utf-8").splitlines()[-1])["rows"]}
    cands = watchlist.build(sectors=sectors)
    path = watchlist.write(cands, _today())
    print(f"watchlist: {len(cands)} candidates -> {path.name}: {' '.join(c['symbol'] for c in cands)}")
    sigs = watchlist.volume_breakout_signals()
    watchlist.write_signals(sigs, _today())
    print(f"VOLUME BREAKOUT (buy at today's open, hold 5 sessions): {', '.join(f'{s['symbol']} x{s['volume_surge']}' for s in sigs) or 'none'}")
    from . import discover, research

    start = (datetime.now() - timedelta(days=400)).strftime("%Y-%m-%d")
    pats = discover.today_signals(research.load_panel(start=start))
    out = config.DATA_DIR / "signals" / f"patterns_{_today()}.json"
    out.write_text(json.dumps(pats, indent=2), encoding="utf-8")
    print(f"PAPER PATTERNS: {', '.join(f'{s['symbol']}({s['source'][4:]})' for s in pats) or 'none'}")
    text = card.morning(sigs, pats, sectors, datetime.now(CAIRO).date(), con)
    from . import health

    issues = health.check()
    if issues:
        text += "\n\n🩺 Data health:\n" + "\n".join(f"  • {i}" for i in issues)
    print(text)
    notify.send(text)


def _write_openstock_signals(rows: list[dict]) -> None:
    """Save OpenStock's picks for the NEXT session's open, with an ATR14 for the disaster stop."""
    from . import refine, research

    if not rows:
        return
    p = research.load_panel(start=(datetime.now() - timedelta(days=60)).strftime("%Y-%m-%d"))
    atr = refine.atr14(p).iloc[-1]
    for r in rows:
        r["atr14"] = round(float(atr.get(r["symbol"], float("nan"))), 4)
    rows = [r for r in rows if r["atr14"] == r["atr14"]]  # drop NaN (unknown symbol)
    nxt = datetime.now(CAIRO).date() + timedelta(days=1)  # next Sun-Thu session
    while nxt.weekday() in (4, 5):
        nxt += timedelta(days=1)
    path = config.DATA_DIR / "signals" / f"openstock_{nxt:%Y-%m-%d}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(rows, indent=2), encoding="utf-8")
    print(f"openstock signals for {nxt}: {len(rows)}")


def _enter_volume_breakouts(con, quotes: dict[str, dict]) -> int:
    """Record today's rule trades (live rule, paper patterns, OpenStock picks) at the session OPEN."""
    rows = []
    for name in ("volume_breakout", "patterns", "openstock"):
        path = config.DATA_DIR / "signals" / f"{name}_{_today()}.json"
        if path.exists():
            rows += json.loads(path.read_text(encoding="utf-8"))
    new = 0
    for s in rows:
        q = quotes.get(s["symbol"])
        # need today's session open: EGXBot quote_time is naive UTC; session 07:00-11:30 UTC
        if not q or not q.get("open") or not str(q.get("quote_time", "")).startswith(datetime.now(timezone.utc).strftime("%Y-%m-%d")):
            continue
        entry = float(q["open"])
        source = s.get("source", "VOLUME_BREAKOUT_5D")
        new += ledger.add(con, {
            "id": f"{source}:{_today()}:{s['symbol']}", "kind": "openstock" if source.startswith("OS_") else "rule",
            "source": source, "symbol": s["symbol"],
            "signal_time": datetime.now(CAIRO).replace(hour=10, minute=0, second=0, microsecond=0).isoformat(),
            "entry": entry, "t1": None, "sl": round(entry - 3 * s["atr14"], 4), "exit_rule": "time:5",
            "setup": f"surge={s.get('volume_surge')}", "raw": s,  # OpenStock rows have no volume_surge
        })
    return new


def _live(con) -> None:
    from .breakout.breakout_watcher import evaluate_once

    date = _today()
    wl = config.DATA_DIR / "watchlist" / f"watchlist_{date}.json"
    if not wl.exists():
        raise SystemExit(f"no watchlist for {date} — run: python -m egx.run pre")
    n, _ = egxbot.snapshot()
    quotes = {q["symbol"]: q for q in json.loads(egxbot.LIVE_QUOTES.read_text(encoding="utf-8"))["quotes"]}
    vb = _enter_volume_breakouts(con, quotes)
    if vb:
        print(f"volume breakout: {vb} trades entered at the open")
    out_dir = config.DATA_DIR / "breakout"
    out_dir.mkdir(parents=True, exist_ok=True)
    decisions = evaluate_once(date, wl, egxbot.LIVE_QUOTES, out_dir / f"state_{date}.jsonl",
                              dry_run=True, report_out=out_dir / f"report_{date}.json")
    new = 0
    for d in decisions:
        if d.get("outcome") in ("BREAKOUT_CONFIRMED", "PRE_BREAKOUT_WATCH") and d.get("price") and d.get("t1") and d.get("sl"):
            # first occurrence per symbol/outcome/day; entry = live price at the alert, as a real order would get
            new += ledger.add(con, {
                "id": f"breakout:{date}:{d['symbol']}:{d['outcome']}", "kind": "breakout", "source": d["outcome"],
                "symbol": d["symbol"], "signal_time": datetime.now(CAIRO).isoformat(timespec="seconds"),
                "entry": d["price"], "t1": d["t1"], "sl": d["sl"], "setup": f"score={d.get('score')}", "raw": d,
            })
    counts: dict[str, int] = {}
    for d in decisions:
        counts[d.get("outcome", "?")] = counts.get(d.get("outcome", "?"), 0) + 1
    print(f"{n} quotes | {len(decisions)} decisions {counts} | {new} new ledger signals")


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(prog="egx")
    sub = ap.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser("fetch-bot", help="read bot messages from Telegram into the ledger")
    f.add_argument("--hours", type=int, default=24)
    i = sub.add_parser("import-bot", help="import old bot_signals_*.json files")
    i.add_argument("files", nargs="+", type=Path)
    for name, hlp in (("update-prices", "daily bars: TradingView (20y), yfinance fallback"),
                      ("update-intraday", "5-minute bars from TradingView (~4-5 months, accumulates)")):
        u = sub.add_parser(name, help=f"{hlp}; default: ledger symbols")
        u.add_argument("symbols", nargs="*")
        u.add_argument("--all", action="store_true", help="every symbol in the last EGXBot snapshot")
    lg = sub.add_parser("egxbot-login", help="weekly: send OTP to your Telegram, then paste it")
    lg.add_argument("--telegram-id", default=os.environ.get("EGXBOT_TELEGRAM_ID"))
    sub.add_parser("snapshot", help="save one EGXBot market-watch snapshot (run every few minutes in session)")
    sub.add_parser("resolve", help="resolve open signals against daily prices")
    sub.add_parser("pre", help="09:30 Cairo: refresh daily bars (all symbols) + build today's breakout watchlist")
    sub.add_parser("live", help="every 2 min in session: EGXBot snapshot -> breakout watcher -> ledger")
    sub.add_parser("post", help="after close: bot messages, 5m bars for ledger symbols, resolve")
    rs = sub.add_parser("research", help="run all hypotheses (v3: all days, Newey-West t) -> data/research_v3.csv")
    rs.add_argument("--holdout", action="store_true", help="also PRINT the 2025+ holdout (look once, at the end)")
    rs.add_argument("--only", nargs="*", help="subset of hypothesis names")
    al = sub.add_parser("alert", help="send the tail of today's job log to the owner's Telegram (used on job failure)")
    al.add_argument("--job", required=True)
    sub.add_parser("health", help="data coverage check (also appended to the morning card)")
    sub.add_parser("report", help="win rate per signal source")
    ts = sub.add_parser("tearsheet", help="quantstats HTML report of net portfolio returns -> data/tearsheet.html")
    ts.add_argument("--source", help="e.g. bot:GOLDEN_STRONG (default: all)")
    args = ap.parse_args(argv)

    con = ledger.connect()
    if args.cmd in ("fetch-bot", "import-bot"):
        sigs = asyncio.run(bot.fetch(args.hours)) if args.cmd == "fetch-bot" else [s for p in args.files for s in _import_json(p)]
        new = sum(ledger.add(con, s) for s in sigs)
        print(f"{len(sigs)} signals read, {new} new")
    elif args.cmd in ("update-prices", "update-intraday"):
        if args.all:
            syms = [q["symbol"] for q in json.loads(egxbot.LIVE_QUOTES.read_text(encoding="utf-8"))["quotes"]]
        else:
            syms = args.symbols or [r[0] for r in con.execute("SELECT DISTINCT symbol FROM signals")]
        if args.cmd == "update-intraday":
            got = tv.update_intraday(syms)
            print(f"TradingView 5m: {sum(got.values())} bars for {sum(1 for n in got.values() if n)}/{len(got)} symbols")
        else:
            got = tv.update_daily(syms)
            rest = [s for s, n in got.items() if not n]
            yf_added = prices.update(rest) if rest else {}
            print(f"TradingView: {sum(got.values())} bars for {len(got) - len(rest)}/{len(got)} symbols; "
                  f"yfinance fallback: {sum(1 for n in yf_added.values() if n)}/{len(rest)} symbols")
    elif args.cmd == "egxbot-login":
        if not args.telegram_id:
            raise SystemExit("pass --telegram-id or set EGXBOT_TELEGRAM_ID in .env")
        print(egxbot.request_code(args.telegram_id).get("message"))
        d = egxbot.login(args.telegram_id, input("code from @egx_stock_analyzer_bot: ").strip())
        print(f"logged in ({d['user'].get('subscription_type')}); token valid until {egxbot.token_expiry():%Y-%m-%d %H:%M} UTC")
    elif args.cmd == "snapshot":
        n, path = egxbot.snapshot()
        print(f"{n} quotes -> {path.name} + live_quotes.json")
    elif args.cmd == "alert":
        log = config.DATA_DIR / "logs" / f"{args.job}_{_today()}.log"
        tail = log.read_text(encoding="utf-8", errors="replace").splitlines()[-15:] if log.exists() else ["(no log file)"]
        ok = notify.send(f"❌ EGX job '{args.job}' failed {datetime.now(CAIRO):%a %H:%M}\n" + "\n".join(tail))
        print("alert sent" if ok else "alert NOT sent")
    elif args.cmd == "health":
        from . import health

        issues = health.check()
        print("\n".join(issues) if issues else "all data sources current")
    elif args.cmd == "pre":
        _pre(con)
    elif args.cmd == "live":
        _live(con)
    elif args.cmd == "post":
        try:
            sigs = asyncio.run(bot.fetch(12))
            print(f"bot: {len(sigs)} signals, {sum(ledger.add(con, s) for s in sigs)} new")
        except Exception as e:  # Telegram down/expired must not block resolution
            print(f"bot fetch failed: {e}")
        syms = [r[0] for r in con.execute("SELECT DISTINCT symbol FROM signals WHERE status = 'OPEN'")]
        print(f"5m bars: {sum(tv.update_intraday(syms).values())} for {len(syms)} open symbols")
        tv.update_daily(syms, bars=30)
        print(f"resolve: {ledger.resolve(con)}")
        try:
            print(f"macro: {tv.update_macro(bars=30)}")
        except Exception as e:
            print(f"macro skipped: {e}")
        print(f"backup: {_backup_ledger(con)}")
        text = card.close_summary(con, _today())
        try:
            liquid = [s for s, v in flow_universe().items()]
            n5 = tv.update_intraday(liquid, bars=120)  # ~2 sessions of 5m bars; history accumulates in the DB
            print(f"5m bars for {sum(1 for v in n5.values() if v)}/{len(liquid)} liquid stocks")
        except Exception as e:
            print(f"intraday top-up skipped: {e}")
        try:
            print(f"close files: {egxbot.close_day_files(datetime.now(timezone.utc).strftime('%Y-%m-%d'))}")
        except Exception as e:
            print(f"close files skipped: {e}")
        try:
            flow = egxbot.trade_flow()
            print(f"trade flow: {egxbot.save_trade_flow(flow).name}, {sum(isinstance(v, dict) and 'error' not in v for v in flow.values())}/{len(flow) - 1} stocks")
        except Exception as e:  # optional source: never fails the post job
            print(f"trade flow skipped: {e}")
        try:
            from . import openstock

            got = openstock.fetch_all()
            print(f"openstock: {openstock.save(got['brief']).name}, {openstock.save_news(got['news'])} new announcements")
            text += "\nMarket: " + openstock.summary(got["brief"])
            _write_openstock_signals(openstock.ledger_signals(got["signals"], _today()))
        except Exception as e:  # optional source: never fails the post job
            print(f"openstock skipped: {e}")
        if datetime.now(CAIRO).weekday() == 3:  # Thursday = last session of the EGX week
            text += "\n\n" + card.scoreboard(con)
        print(text)
        notify.send(text)
    elif args.cmd == "resolve":
        print(f"prices up to {prices.last_date()}: {ledger.resolve(con)}")
    elif args.cmd == "research":
        import pandas as pd

        from . import research

        sectors = _latest_sectors()
        research.HYPOTHESES["sector_momentum"] = research.sector_momentum_factory(sectors)
        unknown = set(args.only or []) - set(research.HYPOTHESES)
        if unknown:
            raise SystemExit(f"unknown hypotheses: {unknown}")
        p = research.load_panel()
        r = pd.concat([research.run_all(p, names=args.only), research.run_all(p, regime=True, names=args.only)], ignore_index=True)
        out = config.DATA_DIR / ("research_v3.csv" if not args.only else f"research_v3_{'_'.join(args.only)}.csv")
        r.to_csv(out, index=False)  # a subset run never overwrites the full table
        pd.set_option("display.width", 220)
        show = r if args.holdout else r[r.period != "holdout"]
        print(show.to_string(index=False))
        ps = research.passes(r)
        print("\nPASSING (design t>=2.5 & validate t>=2 & validate net>0):")
        print(ps.to_string() if len(ps) else "none")
    elif args.cmd == "tearsheet":
        import quantstats as qs

        r = ledger.daily_returns(con, args.source)
        if r.empty:
            raise SystemExit("no closed trades yet")
        out = config.DATA_DIR / "tearsheet.html"
        sharpe, mdd = float(qs.stats.sharpe(r)), float(qs.stats.max_drawdown(r))  # before html(): it mutates its input
        qs.reports.html(r.copy(), output=str(out), title=f"EGX ledger — {args.source or 'all sources'} (net of {config.COST_PCT}% costs)")
        print(f"{len(r)} trading days, total {((1 + r).prod() - 1) * 100:.1f}%, sharpe {sharpe:.2f}, "
              f"max drawdown {mdd * 100:.1f}% -> {out}")
    else:
        cols = ["grp", "n", "m5", "t1", "sl", "amb", "tmo", "nofill", "open", "invalid", "win_rate", "avg_ret", "avg_net"]
        print("  ".join(f"{c:>9}" for c in cols))
        for r in ledger.report(con):
            print("  ".join(f"{str(r[c]):>9}" for c in cols))
        print(f"rules: fill within {config.FILL_WINDOW} sessions, timeout {config.TIMEOUT_SESSIONS}, "
              f"missing SL = entry -{config.DEFAULT_SL_PCT:.0%}, T1+SL same bar = AMBIGUOUS (not a win)")


if __name__ == "__main__":
    main()
