# Results — pattern discovery (PREREG_DISCOVERY_2026-09-11.md)

Funnel: 515 patterns (36 features + pairs with >= 150 design trades)
 -> 100 pass BH-FDR 5% on design 2012-22 (and net > 0)
 -> 16 pass validate 2023-24 (excess > 0, NW t >= 2, net > 0, >= 50 trades)
 -> 12 of 15 positive on the one-time holdout 2025+; 6 significant (t >= 2) there.
Files: discovery_design.csv, discovery_validate.csv, discovery_final.csv.

## What survives: VOLUME + STRENGTH ("power day"), 5-day hold
| pattern | design excess (t) | validate (t) | holdout excess (t) | holdout net | holdout win% |
|---|---|---|---|---|---|
| vol 2x & day +5% | +1.44% (3.44) | +1.23% (2.03) | +3.01% (2.48) | +4.74% | 50.4 |
| 20d high & range expansion | +1.95% (4.75) | +1.65% (2.01) | +3.20% (2.41) | +5.26% | 53.5 |
| vol 3x & range expansion | +1.30% (3.87) | +1.65% (2.12) | +2.46% (2.24) | +4.53% | 53.2 |
| vol 3x & day +5% | +1.51% (2.68) | +1.84% (2.28) | +3.26% (2.19) | +4.96% | 52.2 |
| 20d high & vol 2x | +0.99% (3.50) | +1.50% (2.23) | +2.78% (2.11) | +4.42% | 52.3 |
| day +5% & Thursday | +1.46% (2.95) | +1.62% (2.87) | +4.39% (3.65) | +5.88% | 55.7 (calendar pair, probably luck: watch item) |

## What fails
- Price highs WITHOUT volume: at_55d_high t=5.95 design -> 1.94 validate. Volume is the ingredient that repeats.
- Pure market-regime combos (vol_2x & market_uptrend: validate t 3.13 -> holdout -0.09).

## Accuracy vs profit
Survivors win only 50-56% of trades; the profit is payoff asymmetry (winners > losers), not accuracy.
No pattern in this search combined high accuracy with profit. Combined with the exit test
(T1/SL exits raise win rate but lose money), chasing a high win rate on EGX daily bars is the wrong goal.

## Decision (per pre-registration)
None replaces the live rule: none beats volume_breakout's validate edge (+2.27%). The six go into the live
ledger as PAPER rules (discover.PAPER_PATTERNS, top 5 per pattern by volume surge, next open, 5-session exit).
Caveat: picking which of the 15 to paper-trade used the holdout, so the live ledger is their real test.
