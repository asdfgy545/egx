"""Telegram messages to the owner's private chat ONLY (EGX_ALERT_CHAT_ID). Never broadcasts, never forwards bot content.

Sending must never break a job: send() returns False and logs instead of raising.
"""

from __future__ import annotations

import json
import os
import urllib.parse
import urllib.request

from . import config  # noqa: F401  (loads .env)

MAX_LEN = 4000  # Telegram limit is 4096


def send(text: str) -> bool:
    token, chat = os.environ.get("TELEGRAM_BOT_TOKEN", ""), os.environ.get("EGX_ALERT_CHAT_ID", "")
    if not (token and chat):
        print("notify: TELEGRAM_BOT_TOKEN / EGX_ALERT_CHAT_ID not set, skipped")
        return False
    ok = True
    for i in range(0, max(len(text), 1), MAX_LEN):
        data = urllib.parse.urlencode({"chat_id": chat, "text": text[i:i + MAX_LEN], "disable_web_page_preview": "true"}).encode()
        try:
            with urllib.request.urlopen(f"https://api.telegram.org/bot{token}/sendMessage", data=data, timeout=20) as r:
                ok &= bool(json.loads(r.read()).get("ok"))
        except Exception as e:  # network/HTTP error: report without leaking the token in the URL
            print(f"notify: send failed ({type(e).__name__})")
            ok = False
    return ok
