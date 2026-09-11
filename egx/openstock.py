"""Daily OpenStock market brief (owner's account, Scrapling FetcherSession). One login + one request per day.

/api/market/brief has what we don't compute ourselves: foreign/Egyptian and retail/institutional shares of
traded value (foreign_flow), market breadth, sector rotation. It only returns TODAY, so we save it daily to
build our own history. Personal use only; never redistributed. Stops on any non-200.
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path

from . import config

BASE = "https://openstockeg.com"
OUT_DIR = config.DATA_DIR / "openstock"


API_HEADERS = {"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"}


def _login(s) -> None:
    email, pw = os.environ.get("OPENSTOCK_EMAIL"), os.environ.get("OPENSTOCK_PASSWORD")
    if not (email and pw):
        raise RuntimeError("OPENSTOCK_EMAIL / OPENSTOCK_PASSWORD not set in .env")
    page = s.get(f"{BASE}/login")
    token = page.css('input[name="_token"]::attr(value)').get()
    r = s.post(f"{BASE}/login", data={"_token": token, "email": email, "password": pw})
    if r.status != 200 or "/login" in str(r.url):
        raise RuntimeError(f"OpenStock login failed ({r.status})")


def _json(s, path: str) -> dict:
    time.sleep(3)  # browse like a person
    r = s.get(f"{BASE}/api/{path}", headers=API_HEADERS)
    if r.status != 200:
        raise RuntimeError(f"OpenStock {path} HTTP {r.status}")
    data = json.loads(r.body)
    if not data.get("success"):
        raise RuntimeError(f"OpenStock {path}: success=false")
    return data


def parse_news(page) -> list[dict]:
    """Announcement rows from /news HTML (EGX official disclosures relayed by OpenStock)."""
    out = []
    for item in page.css("div.border-b"):
        ticker = item.css('a[href*="/stocks/"]::text').get()
        title = item.css("p.text-sm::text").get()
        if not (ticker and title):
            continue
        out.append({
            "ticker": ticker.strip(),
            "time": (item.css('span[dir="ltr"]::text').get() or "").strip(),  # '10 Sep 2026 · 15:29' Cairo
            "title": title.strip(),
            "body": " ".join(t.strip() for t in item.css("div.news-body div.text-sm *::text, div.news-body div.text-sm::text").getall() if t.strip()),
            "pdf": item.css('a[href$=".PDF"]::attr(href), a[href$=".pdf"]::attr(href)').get(),
        })
    return out


def fetch_all() -> dict:
    """One session: login + brief + signals + news page 1 (4 requests, 3 s apart)."""
    from scrapling.fetchers import FetcherSession

    with FetcherSession(impersonate="chrome") as s:
        _login(s)
        brief, signals = _json(s, "market/brief"), _json(s, "market/signals")
        time.sleep(3)
        news = parse_news(s.get(f"{BASE}/news"))
    return {"brief": brief, "signals": signals, "news": news}


def backfill_news(max_pages: int = 400, pause: float = 3.0) -> tuple[int, int]:
    """One-time history pull of /news?page=N (oldest pages last). Stops at an empty page or any error.
    Returns (pages_read, new_rows_saved)."""
    from scrapling.fetchers import FetcherSession

    pages = new = 0
    with FetcherSession(impersonate="chrome") as s:
        _login(s)
        for n in range(1, max_pages + 1):
            time.sleep(pause)
            r = s.get(f"{BASE}/news?page={n}")
            if r.status != 200:
                print(f"news backfill: stopped at page {n}, HTTP {r.status}")
                break
            items = parse_news(r)
            if not items:
                break
            pages += 1
            new += save_news(items)
            if n % 20 == 0:
                print(f"news backfill: page {n}, {new} new so far")
    return pages, new


def fetch_brief() -> dict:
    return fetch_all()["brief"]


def save_news(items: list[dict]) -> int:
    """Append unseen announcements to data/announcements.jsonl; returns how many were new."""
    path = config.DATA_DIR / "announcements.jsonl"
    seen = set()
    if path.exists():
        seen = {(r["ticker"], r["time"], r["title"]) for r in map(json.loads, path.read_text(encoding="utf-8").splitlines())}
    new = [x for x in items if (x["ticker"], x["time"], x["title"]) not in seen]
    with path.open("a", encoding="utf-8") as f:
        for x in reversed(new):  # oldest first
            f.write(json.dumps(x, ensure_ascii=False) + "\n")
    return len(new)


def ledger_signals(signals: dict, day: str) -> list[dict]:
    """OpenStock's bullish picks as ledger rows (measured like the bot). Entry = next session open; filled by live."""
    rows = []
    for key, source in (("breakouts", "OS_BREAKOUT"), ("vol_spikes", "OS_VOL_SPIKE"), ("rsi_oversold", "OS_RSI_OVERSOLD")):
        for r in signals.get(key) or []:
            if key == "breakouts" and r.get("break_flag") != "HIGH":
                continue  # bearish breakouts are not buy signals
            rows.append({"symbol": r["ticker"], "source": source, "signal_date": day, "close": r.get("close")})
    return rows


def save(data: dict) -> Path:
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    path = OUT_DIR / f"brief_{data['date']}.json"
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8")
    return path


def summary(data: dict) -> str:
    f, b = data.get("foreign_flow") or {}, data.get("market_breadth") or {}
    rv = f.get("rvsi") or {}
    return (f"foreign {f.get('foreigners_ratio')}% of value (5d avg {f.get('five_session_avg_foreigners')}%) · "
            f"institutions {rv.get('institutes_ratio')}% · breadth {b.get('up')}↑ {b.get('down')}↓ · "
            f"new highs {b.get('new_highs')} / lows {b.get('new_lows')}")
