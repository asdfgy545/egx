"""Daily OHLC bars from egx_prices.db (table prices: symbol, timestamp, open, high, low, close, volume)."""

import sqlite3
from pathlib import Path

from .config import PRICES_DB

Bar = tuple[str, float, float, float, float]  # date, open, high, low, close


def bars(symbol: str, start_date: str, db: Path = PRICES_DB) -> list[Bar]:
    """Bars on/after start_date (YYYY-MM-DD). Prefers SYMBOL.CA rows (longer, fresher), falls back to bare SYMBOL."""
    sym = symbol.upper().removesuffix(".CA")
    with sqlite3.connect(db) as con:
        for s in (f"{sym}.CA", sym):
            rows = con.execute(
                "SELECT substr(timestamp, 1, 10), open, high, low, close FROM prices "
                "WHERE symbol = ? AND substr(timestamp, 1, 10) >= ? AND high IS NOT NULL AND low IS NOT NULL "
                "AND COALESCE(volume, 1) > 0 "  # zero-volume bars = holidays/no trades (yfinance invents them)
                "GROUP BY substr(timestamp, 1, 10) ORDER BY 1",  # old DB stores some days twice (00:00 and 07:00)
                (s, start_date),
            ).fetchall()
            if rows:
                return rows
    return []


def update(symbols: list[str], db: Path = PRICES_DB) -> dict[str, int]:
    """Append missing daily bars from yfinance (unadjusted, to match bot quote prices). Returns rows added per symbol."""
    import yfinance as yf

    added: dict[str, int] = {}
    with sqlite3.connect(db) as con:
        for sym in sorted({s.upper().removesuffix(".CA") for s in symbols}):
            yf_sym = f"{sym}.CA"
            (last,) = con.execute("SELECT substr(max(timestamp), 1, 10) FROM prices WHERE symbol = ?", (yf_sym,)).fetchone()
            df = yf.download(yf_sym, start=last or "2020-01-01", progress=False, auto_adjust=False, multi_level_index=False)
            rows = [
                (yf_sym, f"{ts:%Y-%m-%d} 00:00:00", r.Open, r.High, r.Low, r.Close, r.Volume, r.Close)
                for ts, r in df.iterrows()
                if last is None or f"{ts:%Y-%m-%d}" > last
            ]
            con.executemany(
                "INSERT OR IGNORE INTO prices (symbol, timestamp, open, high, low, close, volume, raw_close) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                rows,
            )
            added[sym] = len(rows)
    return added


def last_date(db: Path = PRICES_DB) -> str | None:
    with sqlite3.connect(db) as con:
        (d,) = con.execute("SELECT substr(max(timestamp), 1, 10) FROM prices").fetchone()
    return d
