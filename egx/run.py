"""CLI: python -m egx.run {fetch-bot,import-bot,resolve,report}"""

from __future__ import annotations

import argparse
import asyncio
import json
from datetime import datetime
from pathlib import Path

from . import bot, config, ledger, prices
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
    u = sub.add_parser("update-prices", help="append new daily bars from yfinance (default: ledger symbols)")
    u.add_argument("symbols", nargs="*")
    sub.add_parser("resolve", help="resolve open signals against daily prices")
    sub.add_parser("report", help="win rate per signal source")
    args = ap.parse_args(argv)

    con = ledger.connect()
    if args.cmd in ("fetch-bot", "import-bot"):
        sigs = asyncio.run(bot.fetch(args.hours)) if args.cmd == "fetch-bot" else [s for p in args.files for s in _import_json(p)]
        new = sum(ledger.add(con, s) for s in sigs)
        print(f"{len(sigs)} signals read, {new} new")
    elif args.cmd == "update-prices":
        syms = args.symbols or [r[0] for r in con.execute("SELECT DISTINCT symbol FROM signals")]
        added = prices.update(syms)
        missing = sorted(s for s, n in added.items() if n == 0)
        print(f"{sum(added.values())} bars added for {len(added) - len(missing)}/{len(added)} symbols; none for: {' '.join(missing)}")
    elif args.cmd == "resolve":
        print(f"prices up to {prices.last_date()}: {ledger.resolve(con)}")
    else:
        cols = ["grp", "n", "t1", "sl", "amb", "tmo", "nofill", "open", "invalid", "win_rate", "avg_ret"]
        print("  ".join(f"{c:>9}" for c in cols))
        for r in ledger.report(con):
            print("  ".join(f"{str(r[c]):>9}" for c in cols))
        print(f"rules: fill within {config.FILL_WINDOW} sessions, timeout {config.TIMEOUT_SESSIONS}, "
              f"missing SL = entry -{config.DEFAULT_SL_PCT:.0%}, T1+SL same bar = AMBIGUOUS (not a win)")


if __name__ == "__main__":
    main()
