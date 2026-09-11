"""Append-only signal ledger + outcome resolver. This is the asset that must never be lost again."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path

from . import config, prices, tv

FINAL = ("T1", "SL", "AMBIGUOUS", "TIMEOUT", "TIME", "NO_FILL", "INVALID")
CLOSED = ("T1", "SL", "TIMEOUT", "TIME")  # have a return

SCHEMA = """
CREATE TABLE IF NOT EXISTS signals (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL,            -- bot | breakout
    source TEXT,                   -- GOLDEN_STRONG, BUY_REC, BREAKOUT_CONFIRMED, ...
    symbol TEXT NOT NULL,
    signal_time TEXT NOT NULL,     -- ISO, Cairo
    entry REAL NOT NULL,
    t1 REAL, t2 REAL, sl REAL,
    sl_assumed INTEGER DEFAULT 0,
    setup TEXT,
    raw TEXT,
    added_at TEXT NOT NULL,
    status TEXT DEFAULT 'OPEN',    -- OPEN | T1 | SL | AMBIGUOUS | TIMEOUT | NO_FILL | INVALID
    fill_date TEXT, exit_date TEXT,
    ret_pct REAL, mfe_pct REAL, mae_pct REAL,
    resolved_at TEXT
)
"""


def connect(db: Path = config.LEDGER_DB) -> sqlite3.Connection:
    db.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(db)
    con.row_factory = sqlite3.Row
    con.execute(SCHEMA)
    cols = {r[1] for r in con.execute("PRAGMA table_info(signals)")}
    if "basis" not in cols:
        con.execute("ALTER TABLE signals ADD COLUMN basis TEXT")  # '5m' or '1d': which bars resolved it
    if "exit_rule" not in cols:
        con.execute("ALTER TABLE signals ADD COLUMN exit_rule TEXT DEFAULT 'targets'")  # 'targets' | 'time:N'
    return con


def _id(sig: dict) -> str:
    key = f"{sig['kind']}|{sig.get('source')}|{sig['symbol']}|{sig['signal_time']}|{sig['entry']}"
    return f"{sig['kind']}:{hashlib.sha1(key.encode()).hexdigest()[:12]}"


def add(con: sqlite3.Connection, sig: dict) -> bool:
    """Insert a signal; returns False if already present (idempotent)."""
    sl, assumed = sig.get("sl"), 0
    if sl is None:
        sl, assumed = round(sig["entry"] * (1 - config.DEFAULT_SL_PCT), 4), 1
    cur = con.execute(
        "INSERT OR IGNORE INTO signals (id, kind, source, symbol, signal_time, entry, t1, t2, sl, sl_assumed, setup, raw, added_at, exit_rule) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            sig.get("id") or _id(sig), sig["kind"], sig.get("source"), sig["symbol"].upper(), sig["signal_time"],
            sig["entry"], sig.get("t1"), sig.get("t2"), sl, assumed, sig.get("setup"),
            sig["raw"] if isinstance(sig.get("raw"), str) else json.dumps(sig.get("raw"), ensure_ascii=False),
            datetime.now().isoformat(timespec="seconds"), sig.get("exit_rule", "targets"),
        ),
    )
    con.commit()
    return cur.rowcount == 1


def resolve_one(entry: float, t1: float | None, sl: float, bars: list[prices.Bar], hold: int | None = None) -> dict:
    """Pure resolution over daily OR intraday bars (bar[0] = 'YYYY-MM-DD[ HH:MM]'), starting at the signal.

    Windows count sessions (distinct dates), so the same rules hold for 1d and 5m bars.
    T1 and SL inside one bar -> AMBIGUOUS (never counted as a win); 5m bars make that rare.
    hold=N (exit_rule 'time:N'): ignore T1, SL is a disaster stop, exit at the close of the Nth session -> 'TIME'.
    """
    if sl >= entry or (hold is None and (not t1 or t1 <= entry)):
        return {"status": "INVALID"}
    horizon = hold or config.TIMEOUT_SESSIONS
    days = sorted({b[0][:10] for b in bars})
    sess = {d: i for i, d in enumerate(days)}
    fill = next((i for i, b in enumerate(bars) if sess[b[0][:10]] < config.FILL_WINDOW and b[3] <= entry <= b[2]), None)
    if fill is None:
        return {"status": "NO_FILL" if len(days) >= config.FILL_WINDOW else "OPEN"}
    fill_sess = sess[bars[fill][0][:10]]
    window = [b for b in bars[fill:] if sess[b[0][:10]] < fill_sess + horizon]
    hi = lo = entry
    for ts, _o, high, low, close in window:
        hi, lo = max(hi, high), min(lo, low)
        hit_t1, hit_sl = hold is None and high >= t1, low <= sl
        status = "AMBIGUOUS" if hit_t1 and hit_sl else "T1" if hit_t1 else "SL" if hit_sl else None
        if status:
            exit_px = {"T1": t1, "SL": sl, "AMBIGUOUS": None}[status]
            return _result(status, bars[fill][0], ts, entry, exit_px, hi, lo)
    if len(days) - fill_sess < horizon:
        return {"status": "OPEN", "fill_date": bars[fill][0], **_excursions(entry, hi, lo)}
    return _result("TIME" if hold else "TIMEOUT", bars[fill][0], window[-1][0], entry, window[-1][4], hi, lo)


def _excursions(entry: float, hi: float, lo: float) -> dict:
    return {"mfe_pct": round((hi / entry - 1) * 100, 2), "mae_pct": round((lo / entry - 1) * 100, 2)}


def _result(status, fill_date, exit_date, entry, exit_px, hi, lo) -> dict:
    ret = round((exit_px / entry - 1) * 100, 2) if exit_px is not None else None
    return {"status": status, "fill_date": fill_date, "exit_date": exit_date, "ret_pct": ret, **_excursions(entry, hi, lo)}


def resolve(con: sqlite3.Connection, prices_db: Path = config.PRICES_DB) -> dict[str, int]:
    """Resolve every non-final signal against daily bars. Returns status counts for rows touched."""
    counts: dict[str, int] = defaultdict(int)
    rows = con.execute(f"SELECT * FROM signals WHERE status NOT IN ({','.join('?' * len(FINAL))})", FINAL).fetchall()
    for r in rows:
        start_utc = datetime.fromisoformat(r["signal_time"]).astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M")
        bars, basis = tv.intraday_bars(r["symbol"], start_utc, db=prices_db), "5m"
        if not bars:
            bars, basis = prices.bars(r["symbol"], r["signal_time"][:10], prices_db), "1d"
        rule = r["exit_rule"] or "targets"
        res = resolve_one(r["entry"], r["t1"], r["sl"], bars, hold=int(rule.split(":")[1]) if rule.startswith("time:") else None)
        counts[f"{res['status']}({basis})"] += 1
        con.execute(
            "UPDATE signals SET status=?, fill_date=?, exit_date=?, ret_pct=?, mfe_pct=?, mae_pct=?, basis=?, resolved_at=? WHERE id=?",
            (res["status"], res.get("fill_date"), res.get("exit_date"), res.get("ret_pct"), res.get("mfe_pct"),
             res.get("mae_pct"), basis, datetime.now().isoformat(timespec="seconds"), r["id"]),
        )
    con.commit()
    return dict(counts)


def report(con: sqlite3.Connection) -> list[dict]:
    """Per-source stats. win_rate = trades with a positive return / (closed + AMBIGUOUS) — ambiguous = not a win."""
    out = []
    closed = ",".join(f"'{s}'" for s in CLOSED)
    for r in con.execute(
        "SELECT kind || ':' || COALESCE(source, '?') AS grp, COUNT(*) n, "
        "SUM(status='T1') t1, SUM(status='SL') sl, SUM(status='AMBIGUOUS') amb, SUM(status IN ('TIMEOUT','TIME')) tmo, "
        "SUM(status='NO_FILL') nofill, SUM(status='OPEN') open, SUM(status='INVALID') invalid, SUM(basis='5m') m5, "
        f"SUM(status IN ({closed}) AND ret_pct > 0) wins, SUM(status IN ({closed})) + SUM(status='AMBIGUOUS') decided, "
        f"AVG(CASE WHEN status IN ({closed}) THEN ret_pct END) avg_ret "
        "FROM signals GROUP BY grp ORDER BY n DESC"
    ):
        d = dict(r)
        d["win_rate"] = round(d["wins"] / d["decided"] * 100, 1) if d["decided"] else None
        d["avg_ret"] = round(d["avg_ret"], 2) if d["avg_ret"] is not None else None
        d["avg_net"] = round(d["avg_ret"] - config.COST_PCT, 2) if d["avg_ret"] is not None else None
        out.append(d)
    return out


def daily_returns(con: sqlite3.Connection, kind_source: str | None = None):
    """Equal-weight portfolio returns by exit day, net of costs: each closed trade uses 1/MAX_OPEN of capital.

    ponytail: ignores capacity (more than MAX_OPEN overlapping trades still all count); simulate slots if it matters.
    """
    import pandas as pd

    q = f"SELECT substr(exit_date, 1, 10) d, ret_pct FROM signals WHERE status IN ({','.join(repr(s) for s in CLOSED)})"
    args: tuple = ()
    if kind_source:
        q += " AND kind || ':' || source = ?"
        args = (kind_source,)
    df = pd.DataFrame(con.execute(q, args).fetchall(), columns=["d", "ret"])
    if df.empty:
        return pd.Series(dtype=float)
    df["net"] = (df["ret"] - config.COST_PCT) / 100 / config.MAX_OPEN
    s = df.groupby("d")["net"].sum()
    s.index = pd.to_datetime(s.index)
    return s.sort_index()
