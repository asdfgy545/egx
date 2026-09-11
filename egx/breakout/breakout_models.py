"""Pure data models for Phase 1 breakout watching."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone
from enum import Enum
from typing import Optional


class AlertOutcome(str, Enum):
    """Phase 1 alert eligibility outcomes."""

    BREAKOUT_CONFIRMED = "BREAKOUT_CONFIRMED"
    PRE_BREAKOUT_WATCH = "PRE_BREAKOUT_WATCH"
    LOG_ONLY = "LOG_ONLY"
    BLOCKED_STALE_QUOTE = "BLOCKED_STALE_QUOTE"
    DO_NOT_CHASE = "DO_NOT_CHASE"
    BLOCKED_INVALID_LEVELS = "BLOCKED_INVALID_LEVELS"


class WatcherState(str, Enum):
    """Dry-run watcher lifecycle states."""

    WATCH = "WATCH"
    PRE_BREAKOUT_WATCH = "PRE_BREAKOUT_WATCH"
    BREAKOUT_CONFIRMED = "BREAKOUT_CONFIRMED"
    DO_NOT_CHASE = "DO_NOT_CHASE"
    T1_HIT = "T1_HIT"
    T2_HIT = "T2_HIT"
    SL_HIT = "SL_HIT"
    BREAKOUT_FAILED = "BREAKOUT_FAILED"
    BLOCKED_STALE_QUOTE = "BLOCKED_STALE_QUOTE"
    LOG_ONLY = "LOG_ONLY"


def empty_outcome_state() -> dict:
    """Return default outcome tracking fields for one watcher decision."""
    return {
        "max_profit_pct": 0.0,
        "max_drawdown_pct": 0.0,
        "hit_T1": False,
        "hit_T2": False,
        "hit_SL": False,
        "false_breakout": False,
        "first_alert_time": None,
        "last_update_time": None,
        "resolved_at": None,
        "final_status": None,
    }


@dataclass(frozen=True)
class WatchlistCandidate:
    """Pre-session watchlist candidate used to derive breakout levels."""

    symbol: str
    entry: float
    t1: float
    sl: float
    t2: Optional[float] = None
    scale1: Optional[float] = None
    breakout_level: Optional[float] = None
    invalidation: Optional[float] = None
    score_pre: Optional[float] = None
    avg_volume_20d: Optional[float] = None
    relative_strength: Optional[float] = None
    macro_support: Optional[float] = None
    fakeout_risk: Optional[float] = None
    signals: tuple[str, ...] = field(default_factory=tuple)
    sector: str = ""
    setup_type: str = "?"
    adv_egp: Optional[float] = None

    def __post_init__(self) -> None:
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("symbol is required")
        object.__setattr__(self, "symbol", symbol)

        for name in ("entry", "t1", "sl"):
            value = getattr(self, name)
            if value <= 0:
                raise ValueError(f"{name} must be positive")

        if not self.sl < self.entry < self.t1:
            raise ValueError("levels must satisfy SL < entry < T1")

        if self.t2 is not None:
            if self.t2 <= 0:
                raise ValueError("t2 must be positive when provided")
            if self.t2 <= self.t1:
                raise ValueError("T2 must be greater than T1")

        if self.scale1 is not None and self.scale1 <= 0:
            raise ValueError("scale1 must be positive when provided")
        if self.breakout_level is not None and self.breakout_level <= 0:
            raise ValueError("breakout_level must be positive when provided")
        if self.invalidation is not None and self.invalidation <= 0:
            raise ValueError("invalidation must be positive when provided")
        if self.avg_volume_20d is not None and self.avg_volume_20d <= 0:
            raise ValueError("avg_volume_20d must be positive when provided")
        for name in ("relative_strength", "macro_support", "fakeout_risk"):
            value = getattr(self, name)
            if value is not None and not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be between 0 and 1 when provided")


@dataclass(frozen=True)
class BreakoutLevels:
    """Executable levels derived from a pre-session candidate."""

    symbol: str
    breakout: float
    entry_low: float
    entry_high: float
    t1: float
    sl: float
    t2: Optional[float] = None
    invalidation: Optional[float] = None

    def __post_init__(self) -> None:
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("symbol is required")
        object.__setattr__(self, "symbol", symbol)

        for name in ("breakout", "entry_low", "entry_high", "t1", "sl"):
            value = getattr(self, name)
            if value <= 0:
                raise ValueError(f"{name} must be positive")

        if self.entry_high < self.entry_low:
            raise ValueError("entry_high must be greater than or equal to entry_low")
        if not self.sl < self.entry_low < self.t1:
            raise ValueError("levels must satisfy SL < entry < T1")
        if self.t2 is not None and self.t2 <= self.t1:
            raise ValueError("T2 must be greater than T1")
        if self.invalidation is not None and self.invalidation >= self.entry_low:
            raise ValueError("invalidation must be below entry")

    @property
    def chase_limit(self) -> float:
        return self.entry_high


@dataclass(frozen=True)
class LiveQuote:
    """Latest local quote snapshot from an executable EGX source."""

    symbol: str
    price: float
    quote_time: datetime
    source: str = "cache"
    volume: Optional[float] = None
    open: Optional[float] = None
    high: Optional[float] = None
    low: Optional[float] = None
    change_pct: Optional[float] = None

    def __post_init__(self) -> None:
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("symbol is required")
        if self.price <= 0:
            raise ValueError("price must be positive")
        if self.volume is not None and self.volume < 0:
            raise ValueError("volume cannot be negative")
        for name in ("open", "high", "low"):
            value = getattr(self, name)
            if value is not None and value <= 0:
                raise ValueError(f"{name} must be positive when provided")
        object.__setattr__(self, "symbol", symbol)

        if self.quote_time.tzinfo is None:
            object.__setattr__(self, "quote_time", self.quote_time.replace(tzinfo=timezone.utc))

    def age_seconds(self, now: datetime) -> float:
        if now.tzinfo is None:
            now = now.replace(tzinfo=timezone.utc)
        return max(0.0, (now - self.quote_time).total_seconds())

    def is_stale(self, now: datetime, max_age_seconds: int) -> bool:
        return self.age_seconds(now) > max_age_seconds


@dataclass(frozen=True)
class BreakoutScoreInput:
    """Normalized scoring inputs for a single live evaluation."""

    levels: BreakoutLevels
    quote: LiveQuote
    now: datetime
    quote_max_age_seconds: int = 90
    relative_strength: float = 0.0
    macro_support: float = 0.0
    volume_ratio: Optional[float] = None
    fakeout_risk: float = 0.5

    def __post_init__(self) -> None:
        if self.levels.symbol != self.quote.symbol:
            raise ValueError("levels and quote symbols must match")
        if self.quote_max_age_seconds <= 0:
            raise ValueError("quote_max_age_seconds must be positive")
        for name in ("relative_strength", "macro_support", "fakeout_risk"):
            value = getattr(self, name)
            if not 0.0 <= value <= 1.0:
                raise ValueError(f"{name} must be between 0 and 1")
        if self.volume_ratio is not None and self.volume_ratio < 0:
            raise ValueError("volume_ratio cannot be negative")
        if self.now.tzinfo is None:
            object.__setattr__(self, "now", self.now.replace(tzinfo=timezone.utc))


@dataclass(frozen=True)
class BreakoutScore:
    """Score components and resulting alert outcome."""

    total: float
    outcome: AlertOutcome
    breakout_proximity: float
    relative_strength: float
    volume_confirmation: float
    macro_support: float
    risk_reward: float
    not_extended: float
    fakeout_risk_low: float
    reason: str = ""

    def __post_init__(self) -> None:
        if not 0.0 <= self.total <= 100.0:
            raise ValueError("total score must be between 0 and 100")
