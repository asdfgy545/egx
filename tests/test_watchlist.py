import sqlite3
from datetime import date, timedelta

from egx import watchlist


def _db(tmp_path, series: dict[str, list[float]], volume=1_000_000):
    db = tmp_path / "p.db"
    con = sqlite3.connect(db)
    con.execute("CREATE TABLE prices (symbol TEXT, timestamp TEXT, open REAL, high REAL, low REAL, close REAL, volume REAL, amount REAL, raw_close REAL)")
    start = date.today() - timedelta(days=100)
    for sym, closes in series.items():
        for i, c in enumerate(closes):
            d = (start + timedelta(days=i)).isoformat()
            con.execute("INSERT INTO prices VALUES (?, ?, ?, ?, ?, ?, ?, NULL, ?)", (f"{sym}.CA", f"{d} 00:00:00", c, c * 1.01, c * 0.99, c, volume, c))
    con.commit()
    return db


def test_picks_liquid_uptrend_near_high_and_sets_atr_levels(tmp_path):
    up = [20 + i * 0.1 for i in range(80)]          # steady uptrend, closes at its high
    down = [30 - i * 0.1 for i in range(80)]        # downtrend: below SMA50
    thin = [20 + i * 0.1 for i in range(80)]        # uptrend but illiquid
    db = _db(tmp_path, {"UPPP": up, "DOWN": down})
    _db_thin = sqlite3.connect(db)
    start = date.today() - timedelta(days=100)
    for i, c in enumerate(thin):
        _db_thin.execute("INSERT INTO prices VALUES ('THIN.CA', ?, ?, ?, ?, ?, 10, NULL, ?)",
                         (f"{(start + timedelta(days=i)).isoformat()} 00:00:00", c, c * 1.01, c * 0.99, c, c))
    _db_thin.commit()

    rows = watchlist.build(db, sectors={"UPPP": "banks"})
    assert [r["symbol"] for r in rows] == ["UPPP"]
    r = rows[0]
    assert r["sector"] == "banks"
    assert r["sl"] < r["entry"] == r["breakout_level"] < r["t1"] < r["t2"]
    atr = r["t1"] - r["entry"]
    assert abs((r["entry"] - r["sl"]) - 0.75 * atr) < 1e-6  # SL 1.5 ATR vs T1 2 ATR
