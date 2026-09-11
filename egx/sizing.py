"""Position sizing for a small account (<100k EGP).

SCHEME = "EQ" (research/RESULTS_SIZING_AGREEMENT_2026-09-11.md, Q4): equal EGP per position = capital / MAX_OPEN.
Equal-risk (1% at a 3-ATR stop) cut max drawdown ~2/3 but also ~80% of the return (same Sharpe) and failed the
pre-registered bar; it stays available as SCHEME = "RISK" for a more cautious account. Expect EQ drawdowns of 20-33%.
  liquidity cap  : MAX_ADV_PCT of the stock's 20-day average turnover per order (both schemes)
  portfolio      : at most MAX_OPEN positions, at most MAX_PER_SECTOR per sector
"""

from __future__ import annotations

from dataclasses import dataclass

RISK_PCT = 0.01
MAX_POS_PCT = 0.20
MAX_ADV_PCT = 0.01
MAX_OPEN = 5
MAX_PER_SECTOR = 2
STOP_ATR = 3.0


@dataclass
class Size:
    shares: int
    egp: float
    binding: str  # which limit decided the size


SCHEME = "EQ"


def size(capital: float, entry: float, atr: float, adv_egp: float | None, scheme: str | None = None) -> Size:
    if capital <= 0 or entry <= 0 or atr <= 0:
        return Size(0, 0.0, "invalid")
    limits = {"liquidity": (adv_egp or float("inf")) * MAX_ADV_PCT}
    if (scheme or SCHEME) == "EQ":
        limits["equal_weight"] = capital / MAX_OPEN
    else:
        limits["risk"] = capital * RISK_PCT / (STOP_ATR * atr) * entry
        limits["position_cap"] = capital * MAX_POS_PCT
    binding = min(limits, key=limits.get)
    shares = int(limits[binding] // entry)
    return Size(shares, round(shares * entry, 2), binding)


def allocate(signals: list[dict], capital: float, open_symbols: set[str], open_sectors: dict[str, int]) -> list[dict]:
    """Keep signals in priority order until MAX_OPEN / MAX_PER_SECTOR are reached; attach sizes. Skipped ones get a reason."""
    slots = MAX_OPEN - len(open_symbols)
    sectors = dict(open_sectors)
    out = []
    for s in signals:
        sec = s.get("sector") or "?"
        if s["symbol"] in open_symbols:
            reason = "already open"
        elif slots <= 0:
            reason = f"max {MAX_OPEN} positions"
        elif sec != "?" and sectors.get(sec, 0) >= MAX_PER_SECTOR:
            reason = f"max {MAX_PER_SECTOR} in sector"
        else:
            reason = ""
        row = dict(s, skip=reason)
        if not reason:
            z = size(capital, s["price"], s["atr14"], s.get("adv_egp"))
            row.update(shares=z.shares, egp=z.egp, binding=z.binding)
            slots -= 1
            sectors[sec] = sectors.get(sec, 0) + 1
            open_symbols = open_symbols | {s["symbol"]}
        out.append(row)
    return out
