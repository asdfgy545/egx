import numpy as np
import pandas as pd

from egx import config, research


def _panel(closes: dict[str, list[float]], opens_offset: float = 0.0) -> research.Panel:
    idx = pd.bdate_range("2023-01-02", periods=len(next(iter(closes.values()))))
    c = pd.DataFrame(closes, index=idx)
    return research.Panel(open=c + opens_offset, high=c * 1.01, low=c * 0.99, close=c, volume=c * 0 + 1e6)


def test_trade_uses_next_open_and_close_after_hold_net_of_costs():
    p = _panel({"AAA": [10, 11, 12, 13, 14, 15]}, opens_offset=-0.5)
    r = research.trade_returns(p, hold=2)
    # signal day 0 -> buy day-1 open (10.5), sell day-2 close (12)
    assert abs(r["AAA"].iloc[0] - ((12 / 10.5 - 1) * 100 - config.COST_PCT)) < 1e-9
    assert np.isnan(r["AAA"].iloc[-1])  # no future bars -> no trade (no look-ahead fill)


def test_every_hypothesis_is_causal():
    """Changing the future (last bar) must never change any earlier score."""
    rng = np.random.default_rng(0)
    cols = {s: list(np.exp(np.cumsum(rng.normal(0, 0.03, 300))) * 10) for s in ("AAA", "BBB", "CCC")}
    p = _panel(cols)
    p.volume = p.volume * pd.DataFrame(rng.uniform(0.2, 5, p.close.shape), index=p.close.index, columns=p.close.columns)
    fut = research.Panel(open=p.open.copy(), high=p.high.copy(), low=p.low.copy(), close=p.close.copy(), volume=p.volume.copy())
    for f in (fut.open, fut.high, fut.low, fut.close, fut.volume):
        f.iloc[-1] *= 3
    fns = dict(research.HYPOTHESES, sector=research.sector_momentum_factory({"AAA": "x", "BBB": "x", "CCC": "y"}),
               combo=research.composite(["momentum", "reversal"]))
    for name, fn in fns.items():
        pd.testing.assert_frame_equal(fn(p).iloc[:-1], fn(fut).iloc[:-1], obj=name)


def test_newey_west_t():
    rng = np.random.default_rng(1)
    noise = pd.Series(rng.normal(0, 1, 5000))
    plain = noise.mean() / (noise.std(ddof=1) / np.sqrt(len(noise)))
    assert abs(research.nw_t(noise, 0) - plain) < 0.01
    assert abs(research.nw_t(noise, 4)) < 3  # no edge -> no significance, even with lags
    # overlapping 5-day sums of noise: NW must shrink the naive t (which is inflated by overlap)
    overlap = noise.rolling(5).sum().dropna() + 0.1
    naive = overlap.mean() / (overlap.std(ddof=1) / np.sqrt(len(overlap)))
    assert research.nw_t(overlap, 4) < naive
    assert research.nw_t(pd.Series(rng.normal(1, 0.1, 500)), 4) > 20


def test_evaluate_counts_only_real_trades():
    closes = {s: [10 + i * (k + 1) * 0.01 for i in range(400)] for k, s in enumerate("ABCDEFGH")}
    p = _panel(closes)
    p.volume = p.volume * 1e3  # liquid
    r = research.evaluate(p, "momentum", hold=10, top_k=2)
    row = r[r.period == "validate"].iloc[0]
    assert row.trades % 2 == 0 and row.trades > 0  # exactly top_k per sampled day
    assert row.win_rate == 100.0  # all prices rise


def test_scores_use_only_past_data():
    p = _panel({"AAA": list(range(10, 140)), "BBB": list(range(140, 10, -1))})
    m = research.momentum(p)
    changed = p.close.copy()
    changed.iloc[-1] *= 10  # tamper with the last day only
    p2 = research.Panel(open=p.open, high=p.high, low=p.low, close=changed, volume=p.volume)
    # momentum skips the last week, so today's close cannot move today's score
    pd.testing.assert_series_equal(m.iloc[-1], research.momentum(p2).iloc[-1])
