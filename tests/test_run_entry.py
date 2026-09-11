import json
from datetime import datetime, timezone

from egx import config, ledger, run


def test_enter_all_signal_kinds_at_open(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)
    today = run._today()
    sig = tmp_path / "signals"
    sig.mkdir()
    (sig / f"volume_breakout_{today}.json").write_text(json.dumps([{"symbol": "MPCO", "atr14": 0.1, "volume_surge": 5.2}]))
    (sig / f"patterns_{today}.json").write_text(json.dumps([{"symbol": "EPCO", "source": "PAT:vol_2x&day_up_5pct", "atr14": 0.4, "volume_surge": 5.9}]))
    (sig / f"openstock_{today}.json").write_text(json.dumps([{"symbol": "KORA", "source": "OS_BREAKOUT", "atr14": 0.2}]))  # no volume_surge
    now = datetime.now(timezone.utc).strftime("%Y-%m-%d 07:05:00")
    quotes = {s: {"symbol": s, "open": o, "quote_time": now} for s, o in (("MPCO", 2.6), ("EPCO", 11.7), ("KORA", 6.8))}
    con = ledger.connect(tmp_path / "l.db")
    assert run._enter_volume_breakouts(con, quotes) == 3
    kinds = dict(con.execute("SELECT symbol, kind FROM signals").fetchall())
    assert kinds == {"MPCO": "rule", "EPCO": "rule", "KORA": "openstock"}
    assert run._enter_volume_breakouts(con, quotes) == 0  # idempotent across the 2-minute runs
