"""TradingView bars via tvkit (anonymous: up to 5,000 bars per request). Daily = 20y history; 5m ≈ 4-5 months.

Verified 2026-09-11 against EGXBot: same closes, no fake holiday bars (yfinance has both problems).
EGX on TradingView is delayed live -> use for history/resolution, never for live entry/SL/T1.
"""

from __future__ import annotations

import asyncio
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from . import config

INTRADAY_SCHEMA = """
CREATE TABLE IF NOT EXISTS intraday (
    symbol TEXT NOT NULL, ts TEXT NOT NULL,  -- bar start, UTC 'YYYY-MM-DD HH:MM'
    interval TEXT NOT NULL, open REAL, high REAL, low REAL, close REAL, volume REAL,
    PRIMARY KEY (symbol, interval, ts)
)
"""


async def _fetch_many(symbols: list[str], interval: str, bars: int, dividends: bool = False) -> dict[str, list]:
    from tvkit.api.chart.ohlcv import OHLCV

    from tvkit.api.chart.models import Adjustment

    out: dict[str, list] = {}
    adj = Adjustment.DIVIDENDS if dividends else Adjustment.SPLITS
    async with OHLCV() as client:
        for sym in symbols:
            ex_sym = sym if ":" in sym else f"EGX:{sym}"
            try:
                out[sym] = await client.get_historical_ohlcv(exchange_symbol=ex_sym, interval=interval, bars_count=bars, adjustment=adj)
            except Exception:  # unknown symbol / delisted on TV
                out[sym] = []
            await asyncio.sleep(0.2)
    return out


def _utc(ts: float, fmt: str) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime(fmt)


DIV_TABLE = "prices_div"  # dividend-adjusted closes for RESEARCH; `prices` stays split-only (= tradable prices)


def _write(con: sqlite3.Connection, table: str, sym: str, bars: list) -> int:
    rows = [(f"{sym}.CA", _utc(b.timestamp, "%Y-%m-%d 00:00:00"), b.open, b.high, b.low, b.close, b.volume, b.close) for b in bars]
    if rows:
        con.execute(f"DELETE FROM {table} WHERE symbol = ? AND substr(timestamp, 1, 10) >= ?", (f"{sym}.CA", rows[0][1][:10]))
        con.executemany(f"INSERT OR REPLACE INTO {table} (symbol, timestamp, open, high, low, close, volume, raw_close) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows)
    return len(rows)


def update_daily(symbols: list[str], db: Path = config.PRICES_DB, bars: int = 5000, dividends: bool = True) -> dict[str, int]:
    """Replace each symbol's daily history from TradingView's first returned date onward, in `prices` (split-only)
    and, if dividends=True, in `prices_div`. A new dividend rescales ALL older adjusted bars, so when a short
    refresh no longer lines up with what is stored, that symbol's adjusted history is re-downloaded in full."""
    syms = sorted({s.upper().removesuffix(".CA") for s in symbols})
    fetched = asyncio.run(_fetch_many(syms, "1D", bars))
    written: dict[str, int] = {}
    with sqlite3.connect(db) as con:
        con.execute(f"CREATE TABLE IF NOT EXISTS {DIV_TABLE} AS SELECT * FROM prices WHERE 0")
        con.execute(f"CREATE UNIQUE INDEX IF NOT EXISTS {DIV_TABLE}_pk ON {DIV_TABLE}(symbol, timestamp)")
        for sym, b in fetched.items():
            written[sym] = _write(con, "prices", sym, b)
    if not dividends:
        return written
    adj = asyncio.run(_fetch_many(syms, "1D", bars, dividends=True))
    stale = []
    with sqlite3.connect(db) as con:
        for sym, b in adj.items():
            if not b:
                continue
            first = _utc(b[0].timestamp, "%Y-%m-%d 00:00:00")
            old = con.execute(f"SELECT close FROM {DIV_TABLE} WHERE symbol = ? AND timestamp = ?", (f"{sym}.CA", first)).fetchone()
            if old and abs(old[0] / b[0].close - 1) > 1e-3:
                stale.append(sym)  # a dividend since the last run rescaled history
            else:
                _write(con, DIV_TABLE, sym, b)
    if stale:
        full = asyncio.run(_fetch_many(stale, "1D", 5000, dividends=True))
        with sqlite3.connect(db) as con:
            for sym, b in full.items():
                con.execute(f"DELETE FROM {DIV_TABLE} WHERE symbol = ?", (f"{sym}.CA",))
                _write(con, DIV_TABLE, sym, b)
    return written


MACRO = {  # name -> TradingView symbol (verified 2026-09-11 for USDEGP; others are standard TV feeds)
    "USDEGP": "FX_IDC:USDEGP", "BRENT": "TVC:UKOIL", "SPX": "SP:SPX", "GOLD": "TVC:GOLD",
    "EGX30": "EGX:EGX30", "EGX70EWI": "EGX:EGX70EWI",
}


def update_macro(db: Path = config.PRICES_DB, bars: int = 5000) -> dict[str, int]:
    """Daily closes of market-context series into table macro(name, date, close). Full replace per series."""
    got = asyncio.run(_fetch_many(list(MACRO.values()), "1D", bars))
    out = {}
    with sqlite3.connect(db) as con:
        con.execute("CREATE TABLE IF NOT EXISTS macro (name TEXT, date TEXT, close REAL, PRIMARY KEY (name, date))")
        for name, sym in MACRO.items():
            b = got.get(sym) or []
            if b:
                con.execute("DELETE FROM macro WHERE name = ?", (name,))
                con.executemany("INSERT OR REPLACE INTO macro VALUES (?, ?, ?)",
                                [(name, _utc(x.timestamp, "%Y-%m-%d"), x.close) for x in b])
            out[name] = len(b)
    return out


def ex_dividend_dates(db: Path = config.PRICES_DB) -> "list[tuple[str, str, float]]":
    """(symbol, ex_date, cumulative factor step) wherever the dividend-adjusted/split-only ratio steps up.
    The ratio changes exactly on ex-dividend days, so this is a free corporate-actions calendar."""
    with sqlite3.connect(db) as con:
        rows = con.execute(
            f"SELECT p.symbol, substr(p.timestamp, 1, 10), d.close / p.close FROM prices p JOIN {DIV_TABLE} d "
            "ON d.symbol = p.symbol AND d.timestamp = p.timestamp WHERE p.close > 0 ORDER BY p.symbol, p.timestamp").fetchall()
    out, prev = [], {}
    for sym, day, ratio in rows:
        if sym in prev and ratio - prev[sym] > 1e-3:
            out.append((sym.removesuffix(".CA"), day, round(ratio - prev[sym], 4)))
        prev[sym] = ratio
    return out


def update_intraday(symbols: list[str], interval: str = "5", db: Path = config.PRICES_DB, bars: int = 5000) -> dict[str, int]:
    """Store the latest intraday bars per symbol. Stored bars accumulate, so history grows past TV's ~5-month window.
    Daily top-up needs only ~1 session (5m: ~55 bars); 5000 on the first run."""
    syms = sorted({s.upper().removesuffix(".CA") for s in symbols})
    fetched = asyncio.run(_fetch_many(syms, interval, bars))
    with sqlite3.connect(db) as con:
        con.execute(INTRADAY_SCHEMA)
        for sym, bars in fetched.items():
            con.executemany(
                "INSERT OR REPLACE INTO intraday (symbol, ts, interval, open, high, low, close, volume) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                [(sym, _utc(b.timestamp, "%Y-%m-%d %H:%M"), interval, b.open, b.high, b.low, b.close, b.volume) for b in bars],
            )
    return {s: len(b) for s, b in fetched.items()}


def intraday_bars(symbol: str, start_utc: str, interval: str = "5", db: Path = config.PRICES_DB) -> list[tuple]:
    """(ts, open, high, low, close) bars starting at/after start_utc ('YYYY-MM-DD HH:MM'). Empty if the table/symbol is missing."""
    with sqlite3.connect(db) as con:
        con.execute(INTRADAY_SCHEMA)
        (first,) = con.execute("SELECT min(ts) FROM intraday WHERE symbol = ? AND interval = ?", (symbol, interval)).fetchone()
        if first is None or first > start_utc:  # coverage must begin before the signal, else fall back to daily
            return []
        return con.execute(
            "SELECT ts, open, high, low, close FROM intraday WHERE symbol = ? AND interval = ? AND ts >= ? AND COALESCE(volume, 1) > 0 ORDER BY ts",
            (symbol, interval, start_utc),
        ).fetchall()
