import numpy as np
import pandas as pd

from egx import discover, research


def _panel(n=400, k=6, seed=5):
    rng = np.random.default_rng(seed)
    idx = pd.bdate_range("2014-01-01", periods=n)
    cols = [f"S{i}" for i in range(k)]
    c = pd.DataFrame(np.exp(np.cumsum(rng.normal(0, 0.02, (n, k)), axis=0)) * 20, index=idx, columns=cols)
    o = c.shift(1).fillna(c) * (1 + rng.normal(0, 0.01, (n, k)))
    v = pd.DataFrame(rng.uniform(1e6, 4e6, (n, k)), index=idx, columns=cols)
    return research.Panel(open=o, high=np.maximum(o, c) * 1.01, low=np.minimum(o, c) * 0.99, close=c, volume=v)


def test_every_feature_is_causal():
    p = _panel()
    fut = research.Panel(*(x.copy() for x in (p.open, p.high, p.low, p.close, p.volume)))
    for f in (fut.open, fut.high, fut.low, fut.close, fut.volume):
        f.iloc[-1] *= 3
    a, b = discover.features(p), discover.features(fut)
    for name in a:
        pd.testing.assert_frame_equal(a[name].iloc[:-1], b[name].iloc[:-1], obj=name)


def test_benjamini_hochberg():
    p = pd.Series([0.001, 0.008, 0.039, 0.041, 0.042, 0.06, 0.074, 0.205, 0.212, 0.216])
    # classic example: at q=0.05 only the first two survive
    assert discover.benjamini_hochberg(p, 0.05).tolist() == [True, True] + [False] * 8


def test_scan_reports_real_trades_only():
    p = _panel()
    p.volume = p.volume * 100  # liquid
    r = discover.scan(p, ("2014-01-01", "2099-01-01"), patterns=[("above_sma50",)])
    row = r.iloc[0]
    assert 0 < row.win_rate < 100 and row.trades > 0
