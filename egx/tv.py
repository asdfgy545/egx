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


async def _fetch_many(symbols: list[str], interval: str, bars: int) -> dict[str, list]:
    from tvkit.api.chart.ohlcv import OHLCV

    out: dict[str, list] = {}
    async with OHLCV() as client:
        for sym in symbols:
            try:
                out[sym] = await client.get_historical_ohlcv(exchange_symbol=f"EGX:{sym}", interval=interval, bars_count=bars)
            except Exception:  # unknown symbol / delisted on TV
                out[sym] = []
            await asyncio.sleep(0.2)
    return out


def _utc(ts: float, fmt: str) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).strftime(fmt)


def update_daily(symbols: list[str], db: Path = config.PRICES_DB, bars: int = 5000) -> dict[str, int]:
    """Replace each symbol's daily history from TradingView's first returned date onward."""
    syms = sorted({s.upper().removesuffix(".CA") for s in symbols})
    fetched = asyncio.run(_fetch_many(syms, "1D", bars))
    written: dict[str, int] = {}
    with sqlite3.connect(db) as con:
        for sym, bars in fetched.items():
            rows = [(f"{sym}.CA", _utc(b.timestamp, "%Y-%m-%d 00:00:00"), b.open, b.high, b.low, b.close, b.volume, b.close) for b in bars]
            if rows:
                con.execute("DELETE FROM prices WHERE symbol = ? AND substr(timestamp, 1, 10) >= ?", (f"{sym}.CA", rows[0][1][:10]))
                con.executemany(
                    "INSERT OR REPLACE INTO prices (symbol, timestamp, open, high, low, close, volume, raw_close) VALUES (?, ?, ?, ?, ?, ?, ?, ?)", rows
                )
            written[sym] = len(rows)
    return written


def update_intraday(symbols: list[str], interval: str = "5", db: Path = config.PRICES_DB) -> dict[str, int]:
    """Store the latest 5,000 intraday bars per symbol. Stored bars accumulate, so history grows past TV's window."""
    syms = sorted({s.upper().removesuffix(".CA") for s in symbols})
    fetched = asyncio.run(_fetch_many(syms, interval, 5000))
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
