# Pre-registration — position sizing (Q4) and signal agreement (Q5). Written before running.

Data: dividend-adjusted panel (prices_div). Periods: design 2012-2022, validate 2023-2024.
Holdout 2025+ is NOT used (already seen); the live ledger is the out-of-sample test.

## Q4 Sizing: equal-EGP vs equal-risk, on the live rule's events (volume_breakout top 5, next open, 5-session exit)
Portfolio sim: start 100,000 EGP, compounding, max 5 open positions (first-come by signal rank), 0.5% cost,
P&L booked at exit. Liquidity cap 1% of ADV20 per order in BOTH schemes.
  S_EQ   : each new position = equity / 5
  S_RISK : shares = 1% of equity / (3 * ATR14), capped at 20% of equity (egx/sizing.py rules)
Metrics per period: total return, CAGR, max drawdown, Sharpe (daily, from exit-date P&L), trades taken.
Adopt S_RISK as the documented sizing only if, in BOTH periods, max drawdown is smaller AND total return is
not more than 10% (relative) lower than S_EQ. Otherwise keep S_EQ... (the card already uses S_RISK; if it fails,
the card switches to S_EQ).

## Q5 Signal agreement
For each liquid stock-day, count how many of the 6 live/paper signals fire (volume_breakout + 5 PAPER_PATTERNS).
Buckets: 1, 2, 3+. Statistic: 5-day excess return (next open -> close t+5 vs same-day liquid average).
Adopt "rank by agreement" (the card's current tie-breaker) only if bucket 3+ minus bucket 1 is > 0 with Welch
t >= 2 in design AND > 0 in validate. Otherwise the card ranks by volume surge only.
