"""CLI: python -m egx.run {fetch-bot,import-bot,resolve,report}"""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import datetime
from pathlib import Path

from . import bot, config, egxbot, ledger, prices, tv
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
    elif args.cmd == "resolve":
        print(f"prices up to {prices.last_date()}: {ledger.resolve(con)}")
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
