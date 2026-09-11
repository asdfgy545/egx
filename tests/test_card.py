from datetime import date

from egx import card, ledger


def test_exit_day_skips_friday_saturday():
    assert card.exit_day(date(2026, 9, 13), closed=set()) == date(2026, 9, 17)   # Sun -> Thu
    assert card.exit_day(date(2026, 10, 4), closed={date(2026, 10, 8)}) == date(2026, 10, 11)  # holiday skipped
    assert card.exit_day(date(2026, 9, 16), closed=set()) == date(2026, 9, 22)   # Wed -> next Tue


def test_morning_card_ranks_live_rule_first_and_merges_patterns(tmp_path, monkeypatch):
    monkeypatch.setenv("EGX_CAPITAL", "100000")
    con = ledger.connect(tmp_path / "l.db")
    vb = [{"symbol": "MPCO", "close": 2.6, "atr14": 0.12, "adv_egp": 5e8, "volume_surge": 5.2}]
    pats = [{"symbol": s, "source": src, "close": 10.0, "atr14": 0.4, "adv_egp": 1e8, "volume_surge": v}
            for s, src, v in [("EPCO", "PAT:vol_2x&day_up_5pct", 5.9), ("MPCO", "PAT:vol_3x&day_up_5pct", 5.2),
                              ("EPCO", "PAT:vol_3x&range_expansion", 5.9)]]
    text = card.morning(vb, pats, {"MPCO": "food", "EPCO": "chem"}, date(2026, 9, 13), con)
    first, second = text.index("MPCO"), text.index("EPCO")
    assert first < second and "LIVE RULE MPCO" in text and "paper EPCO" in text
    assert "patterns: 2" in text and "shares" in text and "Thu 17 Sep" in text
