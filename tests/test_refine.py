import numpy as np
import pandas as pd

from egx import config, refine, research


def _panel(n=300, seed=3):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2015-01-01", periods=n)
    cols = [f"S{i}" for i in range(8)]
    c = pd.DataFrame(np.exp(np.cumsum(rng.normal(0.001, 0.02, (n, 8)), axis=0)) * 20, index=idx, columns=cols)
    o = c.shift(1).fillna(c) * (1 + rng.normal(0, 0.005, (n, 8)))
    v = pd.DataFrame(rng.uniform(1e6, 3e6, (n, 8)), index=idx, columns=cols)
    v.iloc[::17] *= 4  # periodic volume surges -> breakout events
    return research.Panel(open=o, high=np.maximum(o, c) * 1.01, low=np.minimum(o, c) * 0.99, close=c, volume=v)


def test_e0_simulation_matches_research_trade_returns():
    p = _panel()
    ev = refine.events(p)
    assert len(ev) > 0
    sim = refine.simulate(p, ev, "E0")
    ref = research.trade_returns(p, 5)
    expected = pd.Series([ref.at[d, s] for d, s in zip(ev.date, ev.symbol)], index=ev.index)
    pd.testing.assert_series_equal(sim, expected, check_names=False, atol=1e-9)


def test_stop_first_when_stop_and_target_share_a_bar():
    idx = pd.bdate_range("2020-01-01", periods=40)
    c = pd.DataFrame({"X": [10.0] * 40}, index=idx)
    h, l = c * 1.001, c * 0.999
    h.iloc[21], l.iloc[21] = 30.0, 1.0  # huge bar right after entry: both T1 and SL touched
    p = research.Panel(open=c.copy(), high=h, low=l, close=c, volume=c * 0 + 1e7)
    ev = pd.DataFrame({"date": [idx[20]], "symbol": ["X"], "rank": [1], "adv": [1e8]})
    r = refine.simulate(p, ev, "E2").iloc[0]
    atr = refine.atr14(p).iat[20, 0]
    assert abs(r - (((10 - 1.5 * atr) / 10 - 1) * 100 - config.COST_PCT)) < 1e-9


def test_openstock_news_parser_and_signal_mapping():
    from scrapling.parser import Selector

    from egx import openstock

    html = """<div class="border-b"><button><a href="https://openstockeg.com/stocks/SCEM">SCEM</a>
    <span dir="ltr">10 Sep 2026 · 15:29</span><p class="text-sm font-medium">اسمنت سيناء - بيان</p></button>
    <div class="news-body"><div class="text-sm">مضمون الاعلان : قرار<br/>مجلس</div>
    <a href="http://www.egx.com.eg/downloads/Bulletins/1.PDF">pdf</a></div></div>"""
    rows = openstock.parse_news(Selector(html))
    assert rows[0]["ticker"] == "SCEM" and rows[0]["time"].startswith("10 Sep 2026") and rows[0]["pdf"].endswith(".PDF")
    sig = {"breakouts": [{"ticker": "MPCO", "break_flag": "HIGH", "close": 2.6}, {"ticker": "X", "break_flag": "LOW"}],
           "vol_spikes": [{"ticker": "MPCO"}], "rsi_oversold": []}
    assert [(r["symbol"], r["source"]) for r in openstock.ledger_signals(sig, "2026-09-10")] == [
        ("MPCO", "OS_BREAKOUT"), ("MPCO", "OS_VOL_SPIKE")]


def test_portfolio_equal_weight_books_pnl_and_respects_slots():
    p = _panel()
    ev = refine.events(p)
    ret = pd.Series(1.0, index=ev.index)  # every trade +1% net
    eq = refine._portfolio(p, ev, ret, "EQ", max_open=1, adv_pct=1e9)
    assert eq.iloc[-1] > 100_000 and eq.is_monotonic_increasing
    # with one slot, overlapping signals are skipped: gain < 1% per event
    assert eq.iloc[-1] < 100_000 * 1.01 ** len(ev)
