"""EGXBot terminal API client (your own account; token lasts 7 days, re-login weekly with a Telegram OTP).

Endpoints come from the terminal web bundle (egxbot.com/terminal). Free plan: market watch, index summary,
daily history (100 bars), intraday. Signals/active needs a paid plan — bot signals come via Telegram instead.
"""

from __future__ import annotations

import base64
import json
import sqlite3
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

from . import config

API = "https://egxbot.com/api"
TOKEN_FILE = config.DATA_DIR / "egxbot_login.json"
SNAPSHOT_DIR = config.DATA_DIR / "quotes"
LIVE_QUOTES = config.DATA_DIR / "live_quotes.json"  # format read by egx.breakout.live_quote_reader


def _request(path: str, body: dict | None = None, token: str | None = None) -> object:
    req = urllib.request.Request(
        f"{API}/{path.lstrip('/')}",
        data=json.dumps(body).encode() if body is not None else None,
        headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json",
                 **({"Authorization": f"Bearer {token}"} if token else {})},
        method="POST" if body is not None else "GET",
    )
    with urllib.request.urlopen(req, timeout=30) as r:
        return json.loads(r.read().decode("utf-8"))


def request_code(telegram_id: str) -> dict:
    return _request("auth/request-code", {"telegram_id": str(telegram_id)})


def login(telegram_id: str, code: str) -> dict:
    d = _request("auth/login", {"telegram_id": str(telegram_id), "code": str(code)})
    if not (isinstance(d, dict) and d.get("success") and d.get("token")):
        raise RuntimeError(f"EGXBot login failed: {d.get('error') if isinstance(d, dict) else d}")
    TOKEN_FILE.parent.mkdir(parents=True, exist_ok=True)
    TOKEN_FILE.write_text(json.dumps(d), encoding="utf-8")
    return d


def token_expiry(path: Path = TOKEN_FILE) -> datetime | None:
    if not path.exists():
        return None
    payload = json.loads(path.read_text(encoding="utf-8"))["token"].split(".")[1]
    claims = json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))
    return datetime.fromtimestamp(claims["exp"], tz=timezone.utc)


def _token() -> str:
    exp = token_expiry()
    if exp is None or exp <= datetime.now(timezone.utc):
        raise RuntimeError("EGXBot token missing/expired — run: python -m egx.run egxbot-login")
    return json.loads(TOKEN_FILE.read_text(encoding="utf-8"))["token"]


def get(endpoint: str) -> object:
    d = _request(endpoint, token=_token())
    return d.get("data", d) if isinstance(d, dict) and "data" in d else d


def snapshot() -> tuple[int, Path]:
    """Save one market-watch snapshot: append to data/quotes/YYYY-MM-DD.jsonl and refresh live_quotes.json."""
    rows = get("Market/getMarketWatch")
    now = datetime.now(timezone.utc)
    SNAPSHOT_DIR.mkdir(parents=True, exist_ok=True)
    day_file = SNAPSHOT_DIR / f"{now:%Y-%m-%d}.jsonl"
    with day_file.open("a", encoding="utf-8") as f:
        f.write(json.dumps({"fetched_at": now.isoformat(), "rows": rows}, ensure_ascii=False) + "\n")
    quotes = [
        {"symbol": r["symbol"], "price": r["price"], "volume": r.get("volume"), "open": r.get("open"),
         "high": r.get("high"), "low": r.get("low"), "change_pct": r.get("changePercent"),
         "quote_time": r["timestamp"]}  # naive UTC, as the reader assumes
        for r in rows if r.get("price")
    ]
    LIVE_QUOTES.write_text(json.dumps({"source": "egxbot", "fetched_at": now.isoformat(), "quotes": quotes}), encoding="utf-8")
    return len(quotes), day_file


def trade_flow(min_value_egp: float = 10_000_000, pause: float = 1.2) -> dict[str, dict]:
    """Per-stock aggressor flow for today (Market/getTradeSummary: buy vs sell volume by price level), for stocks that
    traded >= min_value_egp today. Saved daily -> our own history of buy/sell pressure per stock."""
    rows = get("Market/getMarketWatch")
    syms = [r["symbol"] for r in rows if (r.get("value") or 0) >= min_value_egp]
    # label with the SESSION date (latest trade timestamp), not the day we fetch it
    out: dict[str, dict] = {"_session": max(str(r.get("timestamp", ""))[:10] for r in rows if (r.get("volume") or 0) > 0)}
    for sym in syms:
        try:
            levels = get(f"Market/getTradeSummary?symbol={sym}") or []
        except Exception as e:  # 429/timeout: keep what we have, never fail the job
            out[sym] = {"error": type(e).__name__}
            time.sleep(pause * 5)
            continue
        buy = sum(l.get("buyVolume") or 0 for l in levels)
        sell = sum(l.get("sellVolume") or 0 for l in levels)
        vwap_buy = sum((l.get("buyVolume") or 0) * l["price"] for l in levels) / buy if buy else None
        out[sym] = {"buy_vol": buy, "sell_vol": sell, "net_vol": buy - sell,
                    "buy_ratio": round(buy / (buy + sell), 4) if buy + sell else None,
                    "vwap_buy": round(vwap_buy, 4) if vwap_buy else None, "levels": len(levels)}
        time.sleep(pause)
    return out


def save_trade_flow(flow: dict[str, dict]) -> Path:
    day = flow.get("_session") or f"{datetime.now(timezone.utc):%Y-%m-%d}"
    path = config.DATA_DIR / "tradeflow" / f"{day}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(flow, indent=1), encoding="utf-8")
    return path


FUND_FIELDS = ("price", "marketCap", "peRatio", "eps", "dividendYield", "freeFloat", "high52Week", "low52Week",
               "avgVolume30D", "liquidity", "sector", "isEgx30", "isEgx70")


def close_day_files(day: str) -> dict[str, str]:
    """After the close: (1) save end-of-day fundamentals from the last snapshot, (2) gzip the day's 2-minute
    snapshot file (~33 MB/day raw -> ~10x smaller). Returns what was written."""
    import gzip
    import shutil

    out: dict[str, str] = {}
    snap = SNAPSHOT_DIR / f"{day}.jsonl"
    if snap.exists():
        last = json.loads(snap.read_text(encoding="utf-8").splitlines()[-1])
        fund = {r["symbol"]: {k: r.get(k) for k in FUND_FIELDS} for r in last["rows"]}
        fpath = config.DATA_DIR / "fundamentals" / f"{day}.json"
        fpath.parent.mkdir(parents=True, exist_ok=True)
        fpath.write_text(json.dumps(fund, ensure_ascii=False), encoding="utf-8")
        out["fundamentals"] = fpath.name
        with snap.open("rb") as src, gzip.open(f"{snap}.gz", "wb") as dst:
            shutil.copyfileobj(src, dst)
        snap.unlink()
        out["snapshots"] = f"{snap.name}.gz"
    return out


def sectors() -> dict[str, str]:
    return {r["symbol"]: r.get("sector") or "" for r in get("Market/getMarketWatch")}


def update_history(symbols: list[str], db: Path = config.PRICES_DB) -> dict[str, int]:
    """Load daily bars (last ~100 sessions) from EGXBot into egx_prices.db as SYMBOL.CA.

    EGXBot is authoritative inside its window: existing rows there (yfinance fills holidays with fake
    zero-volume bars and repeats stale closes) are replaced. Returns bars written per symbol.
    """
    added: dict[str, int] = {}
    with sqlite3.connect(db) as con:
        for sym in sorted({s.upper().removesuffix(".CA") for s in symbols}):
            try:
                bars = get(f"Market/getHistory?symbol={sym}") or []
            except Exception:  # 429 / timeout: skip this symbol, back off, keep going
                added[sym] = 0
                time.sleep(8)
                continue
            rows = [
                (f"{sym}.CA", f"{datetime.fromtimestamp(b['time'], tz=timezone.utc):%Y-%m-%d} 00:00:00",
                 b["open"], b["high"], b["low"], b["close"], b.get("volume"), b["close"])
                for b in bars if b.get("close")
            ]
            if rows:
                start = min(r[1][:10] for r in rows)
                for table in ("prices", "prices_div"):  # no dividend info here: same bars in both
                    con.execute(f"CREATE TABLE IF NOT EXISTS {table} AS SELECT * FROM prices WHERE 0")
                    con.execute(f"DELETE FROM {table} WHERE symbol = ? AND substr(timestamp, 1, 10) >= ?", (f"{sym}.CA", start))
                    con.executemany(
                        f"INSERT OR REPLACE INTO {table} (symbol, timestamp, open, high, low, close, volume, raw_close) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
                        rows,
                    )
            added[sym] = len(rows)
            time.sleep(1.5)  # 0.3 s triggered HTTP 429 on 318 symbols
    return added
