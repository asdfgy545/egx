"""Append-only signal ledger + outcome resolver. This is the asset that must never be lost again."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from collections import defaultdict
from datetime import datetime
from pathlib import Path

from . import config, prices

FINAL = ("T1", "SL", "AMBIGUOUS", "TIMEOUT", "NO_FILL", "INVALID")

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
        "INSERT OR IGNORE INTO signals (id, kind, source, symbol, signal_time, entry, t1, t2, sl, sl_assumed, setup, raw, added_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            sig.get("id") or _id(sig), sig["kind"], sig.get("source"), sig["symbol"].upper(), sig["signal_time"],
            sig["entry"], sig.get("t1"), sig.get("t2"), sl, assumed, sig.get("setup"),
            sig["raw"] if isinstance(sig.get("raw"), str) else json.dumps(sig.get("raw"), ensure_ascii=False),
            datetime.now().isoformat(timespec="seconds"),
        ),
    )
    con.commit()
    return cur.rowcount == 1


def resolve_one(entry: float, t1: float | None, sl: float, bars: list[prices.Bar]) -> dict:
    """Pure daily-bar resolution. bars start on the signal day.

    Daily bars can't order intraday touches: T1 and SL on the same bar -> AMBIGUOUS (never counted as a win).
    """
    if not t1 or t1 <= entry or sl >= entry:
        return {"status": "INVALID"}
    fill = next((i for i, b in enumerate(bars[: config.FILL_WINDOW]) if b[3] <= entry <= b[2]), None)
    if fill is None:
        return {"status": "NO_FILL" if len(bars) >= config.FILL_WINDOW else "OPEN"}
    window = bars[fill : fill + config.TIMEOUT_SESSIONS]
    hi = lo = entry
    for date, _o, high, low, close in window:
        hi, lo = max(hi, high), min(lo, low)
        hit_t1, hit_sl = high >= t1, low <= sl
        status = "AMBIGUOUS" if hit_t1 and hit_sl else "T1" if hit_t1 else "SL" if hit_sl else None
        if status:
            exit_px = {"T1": t1, "SL": sl, "AMBIGUOUS": None}[status]
            return _result(status, bars[fill][0], date, entry, exit_px, hi, lo)
    if len(window) < config.TIMEOUT_SESSIONS:
        return {"status": "OPEN", "fill_date": bars[fill][0], **_excursions(entry, hi, lo)}
    return _result("TIMEOUT", bars[fill][0], window[-1][0], entry, window[-1][4], hi, lo)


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
        res = resolve_one(r["entry"], r["t1"], r["sl"], prices.bars(r["symbol"], r["signal_time"][:10], prices_db))
        counts[res["status"]] += 1
        con.execute(
            "UPDATE signals SET status=?, fill_date=?, exit_date=?, ret_pct=?, mfe_pct=?, mae_pct=?, resolved_at=? WHERE id=?",
            (res["status"], res.get("fill_date"), res.get("exit_date"), res.get("ret_pct"), res.get("mfe_pct"),
             res.get("mae_pct"), datetime.now().isoformat(timespec="seconds"), r["id"]),
        )
    con.commit()
    return dict(counts)


def report(con: sqlite3.Connection) -> list[dict]:
    """Per-source stats. win_rate = T1 / (T1 + SL + AMBIGUOUS) — ambiguous counted as not-a-win."""
    out = []
    for r in con.execute(
        "SELECT kind || ':' || COALESCE(source, '?') AS grp, COUNT(*) n, "
        "SUM(status='T1') t1, SUM(status='SL') sl, SUM(status='AMBIGUOUS') amb, SUM(status='TIMEOUT') tmo, "
        "SUM(status='NO_FILL') nofill, SUM(status='OPEN') open, SUM(status='INVALID') invalid, "
        "AVG(CASE WHEN status IN ('T1','SL','TIMEOUT') THEN ret_pct END) avg_ret "
        "FROM signals GROUP BY grp ORDER BY n DESC"
    ):
        d = dict(r)
        decided = d["t1"] + d["sl"] + d["amb"]
        d["win_rate"] = round(d["t1"] / decided * 100, 1) if decided else None
        d["avg_ret"] = round(d["avg_ret"], 2) if d["avg_ret"] is not None else None
        out.append(d)
    return out
