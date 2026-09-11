# Pre-registration — pattern discovery (written 2026-09-11, before running)

Goal: find conditions on day t (close) that predict the next-open -> close(t+5) return of a stock
BETTER than a random liquid stock on the same day ("excess return"), after 0.5% costs.

Universe/costs/timing: as research.py (ADV20 >= 10M EGP, tradable shares only, buy t+1 open, sell close t+5).
Statistic per pattern: daily mean excess return of stocks meeting the pattern, Newey-West t (lag 4).

Search space (fixed): ~35 binary conditions listed in egx/discover.py FEATURES (trend, position, volume,
volatility, candles, big moves, market regime, relative strength, calendar), every single condition and every
AND-pair. Patterns must have >= 150 stock-trades in design.

Stages:
  1. DESIGN 2012-2022: Benjamini-Hochberg FDR 5% on one-sided p-values (excess > 0), and mean net > 0.
  2. VALIDATE 2023-2024 (only BH survivors): excess > 0, NW t >= 2.0, mean net > 0, >= 50 trades.
  3. HOLDOUT 2025+ (only validate survivors, looked at ONCE): report whatever it shows.
  4. Anything that survives goes to the live ledger as a paper rule; nothing replaces the live rule
     unless it beats volume_breakout on validate AND holdout.
No parameter of a feature may be changed after seeing results; a changed feature is a new search.
