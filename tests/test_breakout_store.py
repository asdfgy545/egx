from egx.breakout.breakout_store import BreakoutStore


def test_jsonl_store_appends_records(tmp_path):
    path = tmp_path / "state.jsonl"
    store = BreakoutStore(path)

    store.append({"date": "2026-05-13", "symbol": "ASPI", "outcome": "PRE_BREAKOUT_WATCH"})
    store.append({"date": "2026-05-13", "symbol": "COMI", "outcome": "LOG_ONLY"})

    records = store.read_records()
    assert [r["symbol"] for r in records] == ["ASPI", "COMI"]


def test_jsonl_store_detects_duplicate_outcome(tmp_path):
    path = tmp_path / "state.jsonl"
    store = BreakoutStore(path)
    store.append({"date": "2026-05-13", "symbol": "ASPI", "outcome": "PRE_BREAKOUT_WATCH"})

    assert store.has_emitted("2026-05-13", "ASPI", "PRE_BREAKOUT_WATCH") is True
    assert store.has_emitted("2026-05-13", "ASPI", "BREAKOUT_CONFIRMED") is False


def test_jsonl_store_gets_latest_symbol_state(tmp_path):
    path = tmp_path / "state.jsonl"
    store = BreakoutStore(path)
    store.append({"date": "2026-05-13", "symbol": "ASPI", "outcome": "PRE_BREAKOUT_WATCH", "price": 10.0})
    store.append({"date": "2026-05-13", "symbol": "COMI", "outcome": "LOG_ONLY", "price": 20.0})
    store.append({"date": "2026-05-13", "symbol": "ASPI", "outcome": "T1_HIT", "price": 10.3})

    latest = store.latest_for("2026-05-13", "aspi")

    assert latest["outcome"] == "T1_HIT"
    assert latest["price"] == 10.3
