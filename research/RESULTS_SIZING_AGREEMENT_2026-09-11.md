# Results — Q4 sizing and Q5 signal agreement (PREREG_SIZING_AGREEMENT_2026-09-11.md). Holdout not used.
Data: dividend-adjusted. Raw: q4_sizing.csv, q5_agreement.csv.

## Q4 Sizing (volume_breakout, 100k EGP start, max 5 open, 1%-of-ADV liquidity cap, nominal EGP)
| period | scheme | total return | CAGR | max drawdown | Sharpe |
|---|---|---|---|---|---|
| design 2012-22 | equal EGP | +787% | 22.1% | −22.3% | 1.55 |
| | 1% risk | +153% | 8.9% | −7.6% | 1.60 |
| validate 2023-24 | equal EGP | +329% | 109.0% | −32.9% | 2.34 |
| | 1% risk | +80% | 34.7% | −12.0% | 2.42 |
Equal-risk lowers drawdown by ~2/3 but gives up ~80% of the return at the same Sharpe: it is mostly idle cash,
i.e. lower exposure, not a better strategy. **Fails the bar (>10% return loss) → sizing = equal EGP (capital/5).**
The card now states the 22–33% drawdown expectation. 2023-24 returns are nominal EGP in a devaluation boom.

## Q5 Signal agreement (live rule + 5 paper patterns)
| bucket | design excess (n) | validate excess (n) |
|---|---|---|
| 1 signal | +1.19% (764) | +1.25% (597) |
| 2 signals | +0.21% (336) | +1.19% (231) |
| 3+ signals | +1.64% (631) | +0.96% (792) |
| 3+ minus 1 | +0.45% (Welch t 0.97) | −0.29% (t −0.50) |
**Fails → more agreeing signals is NOT better. Card ranks by live rule first, then volume surge only.**
(Pattern count stays on the card as information.)
