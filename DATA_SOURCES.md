# Data sources and coverage (updated 2026-09-11)

`python -m egx.run health` checks all of this daily (issues are appended to the morning Telegram card).

| Data | Source | Depth | Refresh | Stored |
|---|---|---|---|---|
| Daily OHLCV, split-adjusted (tradable prices) | TradingView (tvkit) → EGXBot history for the ~40 symbols TV lacks → yfinance last resort | 2001–today, 265 + 43 symbols | pre 08:45 | `prices` |
| Daily OHLCV, dividend-adjusted (research) | TradingView `Adjustment.DIVIDENDS` | same | pre; full re-download when a new dividend rescales history | `prices_div` |
| Ex-dividend dates + size | derived: step in `prices_div / prices` | 1,870 events, 20y | on demand (`tv.ex_dividend_dates`) | — |
| Splits | built into both tables (TradingView split adjustment) | 20y | — | — |
| 5-minute bars | TradingView | ~5 months back + accumulates daily for all liquid stocks (≥10M EGP) | post (120-bar top-up) | `intraday` |
| Live quotes, bid/ask, VWAP, volume | EGXBot free account (weekly OTP) | 2-minute snapshots from 2026-09-13 | live every 2 min | `data/quotes/*.jsonl.gz` |
| Fundamentals (P/E, EPS, div yield, mkt cap, free float) | EGXBot market watch | end-of-day, from 2026-09-11 | post | `data/fundamentals/` |
| Per-stock buy vs sell volume (aggressor flow) | EGXBot getTradeSummary | from 2026-09-10, ~145 liquid stocks | post | `data/tradeflow/` |
| Market-wide foreign/Egyptian + retail/institution shares, breadth, sector rotation | OpenStock /api/market/brief | from 2026-09-10 | post | `data/openstock/` |
| OpenStock daily picks (scored in ledger) | OpenStock /api/market/signals | from 2026-09-10 | post → entered next open | ledger kind `openstock` |
| Company announcements (EGX official, with PDF) | OpenStock /news | ~6 weeks back (all OpenStock exposes) + daily | post | `data/announcements.jsonl` |
| USD/EGP, Brent, S&P 500, gold, EGX30, EGX70 | TradingView | 20y (SPX/EGX70 ~10y) | post | `macro` |
| Sectors | EGXBot | current | daily | fundamentals file |
| Holidays | `holidays.EG` (card estimate only; ledger counts real sessions) | forward | — | — |

## Gaps that cannot be closed for free (and what limits their damage)
1. **Delisted stocks (survivorship bias).** TradingView keeps almost no dead EGX symbols (1 of 38 found);
   our DB retains 8 + ALMF. Mitigation: every rule is judged vs a random pick from the SAME universe.
2. **Per-stock foreign/institutional flows and their history.** Only market-wide shares exist (OpenStock, today
   only). Proxy: per-stock aggressor buy/sell (EGXBot), collected daily from now.
3. **Announcement history older than ~6 weeks.** egx.com.eg is behind F5 bot protection (we do not evade it);
   OpenStock exposes ~380 recent items. The research-critical corporate actions (dividends, splits) are
   covered for 20 years via TradingView adjustments.
4. **Historical fundamentals.** Only forward from 2026-09-11.
5. **Intraday history older than ~5 months.** Accumulates from now; TradingView account login would extend it.
6. **Bot live signals.** EGXBot paid plan only.
7. **Single machine.** Backups: code → private GitHub, ledger → OneDrive nightly; prices re-downloadable
   in ~20 min. A VPS removes the laptop dependency.
