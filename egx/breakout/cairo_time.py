"""Shared Cairo timezone and date helper for bot modules."""

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

CAIRO = ZoneInfo("Africa/Cairo")


def cairo_now() -> datetime:
    return datetime.now(CAIRO)


def cairo_date(offset_days: int = 0) -> str:
    """Return Cairo-local date string YYYY-MM-DD, offset by N days."""
    return (cairo_now() - timedelta(days=offset_days)).strftime("%Y-%m-%d")
