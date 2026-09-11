from egx import sizing


def test_risk_limit_binds_for_calm_liquid_stock():
    z = sizing.size(100_000, entry=50.0, atr=2.0, adv_egp=500e6, scheme="RISK")
    # 1% risk = 1000 EGP / (3*2 per share) = 166 shares -> 8,300 EGP
    assert (z.shares, z.binding) == (166, "risk")


def test_position_cap_binds_for_very_calm_stock():
    z = sizing.size(100_000, entry=10.0, atr=0.01, adv_egp=1e9, scheme="RISK")
    assert z.binding == "position_cap" and z.egp <= 20_000


def test_liquidity_cap_binds_for_thin_stock():
    z = sizing.size(100_000, entry=1.0, atr=0.05, adv_egp=500_000)
    assert z.binding == "liquidity" and z.egp <= 5_000


def test_allocate_respects_slots_sectors_and_open_positions():
    sig = [{"symbol": s, "sector": sec, "price": 10.0, "atr14": 0.5, "adv_egp": 1e8}
           for s, sec in [("A", "banks"), ("B", "banks"), ("C", "banks"), ("D", "food"), ("E", "food"), ("F", "re")]]
    out = sizing.allocate(sig, 100_000, open_symbols={"E", "X"}, open_sectors={"food": 1})
    taken = [r["symbol"] for r in out if not r["skip"]]
    assert taken == ["A", "B", "D"]  # 5 slots - 2 open = 3; C blocked by banks cap; E already open
    assert {r["symbol"]: r["skip"] for r in out}["C"] == "max 2 in sector"


def test_default_scheme_is_equal_weight():
    z = sizing.size(100_000, entry=10.0, atr=0.5, adv_egp=1e9)
    assert (z.binding, z.egp) == ("equal_weight", 20_000.0)
