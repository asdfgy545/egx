"""Symbol -> sector map from data/egx_tickers_master.csv (empty if the file is missing)."""

import csv
import os
from pathlib import Path

MASTER_CSV = Path(os.environ.get("EGX_DATA_DIR") or Path(__file__).resolve().parents[2] / "data") / "egx_tickers_master.csv"


def load_sectors(path: Path = MASTER_CSV) -> dict[str, str]:
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig", newline="") as f:
        rows = list(csv.DictReader(f))
    if not rows:
        return {}
    sym_col = next((c for c in rows[0] if c in ("الرمز", "ticker", "symbol")), None)
    sec_col = next((c for c in rows[0] if c in ("القطاع", "sector")), None)
    if not (sym_col and sec_col):
        return {}
    return {r[sym_col].strip().upper(): r[sec_col].strip() for r in rows if r[sym_col] and r[sec_col]}


SYMBOL_SECTOR = load_sectors()
