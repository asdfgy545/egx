"""Parse @egx_stock_analyzer_bot entry signals. Parsing ported from aa/src/bot/signal_listener.py."""

from __future__ import annotations

import os
import re
from datetime import datetime, timedelta

from .breakout.cairo_time import CAIRO
from .breakout.setup_classifier import classify_setup

BOT_USERNAME = "egx_stock_analyzer_bot"

# Order matters: specific before generic.
_SIGNAL_PATTERNS = [
    ("GOLDEN_STRONG", "فرصة ذهبية قوية"),
    ("GOLDEN_EXCEPTIONAL", "فرصة ذهبية استثنائية"),
    ("GOLDEN_PREMIUM", "فرصة ذهبية"),
    ("BUY_REC", "توصية شراء جديدة"),
    ("POSITION_BOOST", "فرصة تعزيز مراكز"),
    ("PORTFOLIO_BUY", "صفقة المحفظة الذكية"),
]
# Risk-warning buys. Old code dropped them; we keep them labelled so the ledger can measure them too.
_WARNING_PATTERNS = ["مخاطرة متوسط", "مستوى مخاطرة"]

_PF = r"(\d+[\.\,٫]?\d*)"


def _to_float(s: str) -> float:
    return float(s.strip().replace("٫", ".").replace(",", "."))


def detect_signal_type(text: str) -> str | None:
    for sig_type, phrase in _SIGNAL_PATTERNS:
        if phrase in text:
            if sig_type == "PORTFOLIO_BUY" and "بيع" in text[:200]:
                return None
            if any(w in text for w in _WARNING_PATTERNS):
                return f"{sig_type}_WARNING"
            return sig_type
    return None


def extract_ticker(text: str) -> str | None:
    m = re.search(r"\(([A-Z]{4,5})(?:\.CA)?\)", text) or re.search(r"\b([A-Z]{4,5})\.CA\b", text, re.IGNORECASE)
    return m.group(1).upper() if m else None


def extract_prices(text: str) -> dict[str, float | None]:
    text = text.replace("‎", "").replace("‏", "")
    out: dict[str, float | None] = {"entry": None, "t1": None, "t2": None, "t3": None, "sl": None}
    for pat in (
        rf"(?:Entry|الدخول|سعر\s*(?:الدخول|الشراء)|شراء\s*من|سهم\s*بـ)\s*[:\-ـ]?\s*\*?\*?\s*{_PF}",
        rf"{_PF}\s*(?:جنيه|EGP|ج\.م)",
    ):
        if m := re.search(pat, text, re.IGNORECASE):
            out["entry"] = _to_float(m.group(1))
            break
    targets = {
        "t1": [r"⚡\s*الأول", r"T1", r"الهدف\s*الأول", r"هدف\s*1", r"TP1"],
        "t2": [r"⚡\s*الثاني", r"T2", r"الهدف\s*الثاني", r"هدف\s*2", r"TP2"],
        "t3": [r"⚡\s*الثالث", r"T3", r"الهدف\s*الثالث", r"هدف\s*3", r"TP3"],
    }
    for key, labels in targets.items():
        for lp in labels:
            if m := re.search(rf"{lp}\s*[:\-ـ]?\s*\*?\*?\s*{_PF}", text, re.IGNORECASE):
                out[key] = _to_float(m.group(1))
                break
    for pat in (
        rf"وقف\s*(?:الخسارة)?\s*[:\-ـ]?\s*\*?\*?\s*{_PF}",
        rf"(?:SL|Stop\s*Loss|إيقاف\s*الخسارة)\s*[:\-ـ]?\s*{_PF}",
    ):
        if m := re.search(pat, text, re.IGNORECASE):
            out["sl"] = _to_float(m.group(1))
            break
    return out


def _setup(text: str) -> str:
    factors = []
    if any(k in text for k in ("ماكد", "MACD", "تقاطع إيجابي")):
        factors.append("MACD_BULLISH")
    if (m := re.search(r"(?:volume|حجم|التداول)\s*(?:>|أكبر\s*من|أعلى\s*من|فوق)?\s*(\d+)\s*%?", text, re.IGNORECASE)) and int(m.group(1)) > 150:
        factors.append("VOLUME_SPIKE_HIGH")
    if (m := re.search(r"(?:ADX|مؤشر\s*الاتجاه)\s*(?:>|أكبر\s*من|أعلى\s*من|فوق)?\s*(\d+)", text, re.IGNORECASE)) and int(m.group(1)) > 45:
        factors.append("STRONG_TREND")
    return classify_setup(factors)


def parse_message(text: str, msg_time: datetime, msg_id: int | None = None) -> dict | None:
    """One bot message -> ledger signal dict, or None if it is not an entry signal."""
    sig_type = detect_signal_type(text)
    ticker = extract_ticker(text) if sig_type else None
    if not ticker:
        return None
    p = extract_prices(text)
    if p["entry"] is None:
        return None
    return {
        "id": f"bot:{msg_id}" if msg_id is not None else None,
        "kind": "bot",
        "source": sig_type,
        "symbol": ticker,
        "signal_time": msg_time.astimezone(CAIRO).isoformat(),  # message time, not fetch time
        "entry": p["entry"],
        "t1": p["t1"],
        "t2": p["t2"],
        "sl": p["sl"],
        "setup": _setup(text),
        "raw": text,
    }


async def fetch(hours: int = 24, limit: int = 500) -> list[dict]:
    """Read recent bot messages via Telethon (needs TELEGRAM_API_ID/API_HASH/SESSION_STRING)."""
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    api_id, api_hash, session = (os.environ.get(k, "") for k in ("TELEGRAM_API_ID", "TELEGRAM_API_HASH", "TELEGRAM_SESSION_STRING"))
    if not (api_id and api_hash and session):
        raise RuntimeError("Set TELEGRAM_API_ID, TELEGRAM_API_HASH, TELEGRAM_SESSION_STRING in egx/.env")
    cutoff = datetime.now(CAIRO) - timedelta(hours=hours)
    out = []
    async with TelegramClient(StringSession(session), int(api_id), api_hash) as client:
        if not await client.is_user_authorized():
            raise RuntimeError("Telegram session expired")
        async for msg in client.iter_messages(BOT_USERNAME, limit=limit):
            if msg.date.astimezone(CAIRO) < cutoff:
                break
            if sig := parse_message(msg.text or "", msg.date, msg.id):
                out.append(sig)
    return out
