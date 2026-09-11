from datetime import datetime

from egx import bot, ledger
from egx.breakout.cairo_time import CAIRO

MSG = (
    "⭐🥇 فرصة ذهبية قوية\n"
    "بنك فيصل (FAIT.CA)\n"
    "💰 **سعر الشراء:** ‎77.3‎ جنيه\n"
    "⚡ الأول: 80.2 (3.7%)\n⚡ الثاني: 82.0 (6%)\n⚡ الثالث: 85.1 (10%)\n"
    "🛡️ **وقف الخسارة:** 74.4\n"
    "MACD إيجابي، حجم التداول 180%"
)


def _bar(d, o, h, l, c):
    return (f"2026-05-{d:02d}", o, h, l, c)


def test_parse_golden_message():
    s = bot.parse_message(MSG, datetime(2026, 5, 6, 10, 30, tzinfo=CAIRO), msg_id=42)
    assert s["id"] == "bot:42"
    assert (s["source"], s["symbol"]) == ("GOLDEN_STRONG", "FAIT")
    assert (s["entry"], s["t1"], s["t2"], s["sl"]) == (77.3, 80.2, 82.0, 74.4)
    assert s["signal_time"].startswith("2026-05-06T10:30")


def test_warning_buys_are_labelled_not_dropped():
    assert bot.detect_signal_type("توصية شراء جديدة مستوى مخاطرة متوسط") == "BUY_REC_WARNING"
    assert bot.detect_signal_type("صفقة المحفظة الذكية بيع") is None
    assert bot.parse_message("hello", datetime.now(CAIRO)) is None


def test_resolve_t1_sl_ambiguous_nofill_timeout_open():
    e, t1, sl = 10.0, 10.4, 9.7
    assert ledger.resolve_one(e, t1, sl, [_bar(1, 10, 10.1, 9.9, 10), _bar(2, 10, 10.5, 9.9, 10.4)])["status"] == "T1"
    r = ledger.resolve_one(e, t1, sl, [_bar(1, 10, 10.1, 9.9, 10), _bar(2, 10, 10.1, 9.6, 9.7)])
    assert (r["status"], r["ret_pct"], r["mae_pct"]) == ("SL", -3.0, -4.0)
    assert ledger.resolve_one(e, t1, sl, [_bar(1, 10, 10.5, 9.6, 10)])["status"] == "AMBIGUOUS"
    # price never trades down to entry within the fill window
    assert ledger.resolve_one(e, t1, sl, [_bar(1, 10.2, 10.3, 10.1, 10.2), _bar(2, 10.2, 10.3, 10.1, 10.2)])["status"] == "NO_FILL"
    flat = [_bar(d, 10, 10.1, 9.9, 10.05) for d in range(1, 12)]
    r = ledger.resolve_one(e, t1, sl, flat)
    assert (r["status"], r["ret_pct"]) == ("TIMEOUT", 0.5)
    assert ledger.resolve_one(e, t1, sl, flat[:3])["status"] == "OPEN"
    assert ledger.resolve_one(e, None, sl, flat)["status"] == "INVALID"


def test_intraday_bars_order_touches_that_daily_calls_ambiguous():
    e, t1, sl = 10.0, 10.4, 9.7
    day = [_bar(1, 10, 10.5, 9.6, 10)]
    assert ledger.resolve_one(e, t1, sl, day)["status"] == "AMBIGUOUS"
    five_min = [("2026-05-01 08:00", 10, 10.1, 9.95, 10), ("2026-05-01 08:05", 10, 10.5, 10.0, 10.4),
                ("2026-05-01 10:00", 10.4, 10.4, 9.6, 9.7)]
    r = ledger.resolve_one(e, t1, sl, five_min)
    assert (r["status"], r["exit_date"]) == ("T1", "2026-05-01 08:05")
    # sessions, not bars: 3 bars on one day never trigger the 2-session NO_FILL rule
    above = [("2026-05-01 08:00", 11, 11, 10.9, 11)] * 3
    assert ledger.resolve_one(e, t1, sl, above)["status"] == "OPEN"


def test_time_exit_ignores_target_and_exits_after_n_sessions():
    e, sl = 10.0, 9.0
    bars = [_bar(d, 10, 10 + d * 0.3, 9.8, 10 + d * 0.2) for d in range(1, 9)]  # rallies through any T1
    r = ledger.resolve_one(e, None, sl, bars, hold=5)
    assert (r["status"], r["exit_date"], r["ret_pct"]) == ("TIME", "2026-05-05", 10.0)  # close of 5th session
    assert ledger.resolve_one(e, None, sl, bars[:3], hold=5)["status"] == "OPEN"
    crash = bars[:2] + [_bar(3, 10, 10.1, 8.5, 8.7)] + bars[3:]
    assert ledger.resolve_one(e, None, sl, crash, hold=5)["status"] == "SL"  # disaster stop still works


def test_add_is_idempotent_and_assumes_sl(tmp_path):
    con = ledger.connect(tmp_path / "l.db")
    s = {"kind": "bot", "source": "BUY_REC", "symbol": "comi", "signal_time": "2026-05-06T10:00:00+03:00", "entry": 100.0, "t1": 104.0}
    assert ledger.add(con, s) is True
    assert ledger.add(con, s) is False
    row = con.execute("SELECT symbol, sl, sl_assumed, status FROM signals").fetchone()
    assert tuple(row) == ("COMI", 97.0, 1, "OPEN")
