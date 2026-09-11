"""Paths and resolver rules. Every number here is a stated assumption, not a fitted parameter."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _load_dotenv(path: Path = ROOT / ".env") -> None:
    if not path.exists():
        return
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        key, sep, val = line.partition("=")
        if sep and key.strip() and not key.lstrip().startswith("#"):
            os.environ.setdefault(key.strip(), val.strip().strip('"').strip("'"))


_load_dotenv()

DATA_DIR = Path(os.environ.get("EGX_DATA_DIR") or ROOT / "data")
PRICES_DB = Path(os.environ.get("EGX_PRICES_DB") or DATA_DIR / "egx_prices.db")
LEDGER_DB = Path(os.environ.get("EGX_LEDGER_DB") or DATA_DIR / "ledger.db")

# Resolver rules (daily bars)
FILL_WINDOW = 2         # sessions (incl. signal day) for price to trade through entry, else NO_FILL
TIMEOUT_SESSIONS = 10   # sessions after fill before exiting at close
DEFAULT_SL_PCT = 0.03   # bot signals ship without SL; assume entry -3%. MFE/MAE are stored so any SL can be re-simulated.
INDICES = {"EGX30", "EGX30CAPPED", "EGX35-LV", "EGX70 EWI", "EGX100 EWI", "EGX70EWI", "EGX100EWI", "SHARIAH", "TAMAYUZ"}


def tradable(symbol: str) -> bool:
    """Ordinary shares only: no indices, rights (_R1), bonds/long codes (EGMKM001DM19)."""
    s = symbol.upper().removesuffix(".CA")
    return s not in INDICES and not s.startswith("EGX") and len(s) <= 6 and s.isalnum()


COST_PCT = 0.5          # round trip: ~0.3% slippage (old project's model) + ~0.1% commission each side
MAX_OPEN = 3            # portfolio slots for the equity curve (old rule: max 3 concurrent picks)
