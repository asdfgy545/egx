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


def fetch_brief() -> dict:
    from scrapling.fetchers import FetcherSession

    email, pw = os.environ.get("OPENSTOCK_EMAIL"), os.environ.get("OPENSTOCK_PASSWORD")
    if not (email and pw):
        raise RuntimeError("OPENSTOCK_EMAIL / OPENSTOCK_PASSWORD not set in .env")
    with FetcherSession(impersonate="chrome") as s:
        page = s.get(f"{BASE}/login")
        token = page.css('input[name="_token"]::attr(value)').get()
        r = s.post(f"{BASE}/login", data={"_token": token, "email": email, "password": pw})
        if r.status != 200 or "/login" in str(r.url):
            raise RuntimeError(f"OpenStock login failed ({r.status})")
        time.sleep(3)  # browse like a person
        r = s.get(f"{BASE}/api/market/brief", headers={"Accept": "application/json", "X-Requested-With": "XMLHttpRequest"})
        if r.status != 200:
            raise RuntimeError(f"OpenStock brief HTTP {r.status}")
        data = json.loads(r.body)
    if not data.get("success"):
        raise RuntimeError("OpenStock brief: success=false")
    return data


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
