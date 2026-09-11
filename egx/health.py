"""Daily data-coverage check: catches gaps before they silently distort signals or research."""

from __future__ import annotations

import json
import sqlite3
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from . import config, egxbot


def _latest_file_date(folder: Path, pattern: str) -> str | None:
    files = sorted(folder.glob(pattern))
    return files[-1].stem.split("_")[-1] if files else None


def check(db: Path = config.PRICES_DB, today: date | None = None) -> list[str]:
    today = today or date.today()
    issues: list[str] = []
    exp = egxbot.token_expiry()
    if exp is None or exp - datetime.now(timezone.utc) < timedelta(days=2):
        issues.append(f"EGXBot login expires {exp:%a %d %b}" if exp else "EGXBot login missing")
    with sqlite3.connect(db) as con:
        (last,) = con.execute("SELECT substr(max(timestamp), 1, 10) FROM prices WHERE symbol LIKE '%.CA'").fetchone()
        if last and (today - date.fromisoformat(last)).days > 5:
            issues.append(f"daily prices stale: last bar {last}")
        live = []
        if egxbot.LIVE_QUOTES.exists():
            # only stocks that actually traded in the last session: EGXBot stamps suspended names with a fresh
            # quote_time but volume 0, so volume is the reliable "is it trading" signal
            live = [q["symbol"] for q in json.loads(egxbot.LIVE_QUOTES.read_text(encoding="utf-8"))["quotes"]
                    if config.tradable(q["symbol"]) and (q.get("volume") or 0) > 0]
        stale = []
        for s in live:
            row = con.execute("SELECT substr(max(timestamp), 1, 10) FROM prices WHERE symbol = ?", (f"{s}.CA",)).fetchone()
            if not row[0] or (last and row[0] < (date.fromisoformat(last) - timedelta(days=7)).isoformat()):
                stale.append(s)
        if stale:
            issues.append(f"{len(stale)} traded stocks without recent bars: {' '.join(stale[:12])}")
        div = con.execute("SELECT substr(max(timestamp), 1, 10) FROM prices_div").fetchone() if \
            con.execute("SELECT 1 FROM sqlite_master WHERE name='prices_div'").fetchone() else (None,)
        if last and div[0] and div[0] < last:
            issues.append(f"dividend-adjusted table behind: {div[0]} < {last}")
        macro = con.execute("SELECT name, max(date) FROM macro GROUP BY name").fetchall() if \
            con.execute("SELECT 1 FROM sqlite_master WHERE name='macro'").fetchone() else []
        old = [n for n, d in macro if (today - date.fromisoformat(d)).days > 7]
        if old:
            issues.append(f"macro series stale: {' '.join(old)}")
    for name, folder, pat in (("OpenStock brief", config.DATA_DIR / "openstock", "brief_*.json"),
                              ("trade flow", config.DATA_DIR / "tradeflow", "*.json")):
        d = _latest_file_date(folder, pat)
        if d is None or (today - date.fromisoformat(d)).days > 5:
            issues.append(f"{name} not collected since {d}")
    return issues
