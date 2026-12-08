"""Defaults for deterministic recommendation rules."""

from dataclasses import dataclass


@dataclass(frozen=True)
class Config:
    # Complete Monday-to-Sunday weeks used for impact scenarios.
    lookback_weeks: int = 4
    # Minimum usable historical weeks per candidate.
    min_weeks: int = 3
    # Minimum placed orders per channel or COD cluster, or delivered orders per SKU.
    min_orders: int = 30
    # Next four weeks are the application horizon.
    horizon_weeks: int = 4
    # Blended ROAS must strictly exceed this multiple.
    healthy_roas: float = 3.0
    # Stock coverage must be below this many days.
    restock_cover_days: float = 7.0
    # Reject snapshots older than this many days.
    max_snapshot_age_days: int = 7
    # Median weekly cluster rate must exceed overall COD by at least this fraction.
    cod_rto_gap: float = 0.08
    # Maximum candidate transfer as a fraction of median recent source spend.
    budget_transfer_share: float = 0.10
    # Include alerts this many calendar days back, inclusive.
    anomaly_days: int = 90
    # Maximum gap between same-channel, same-direction alerts in one incident.
    anomaly_merge_gap_days: int = 3

    def __post_init__(self):
        if not 2 <= self.min_weeks <= self.lookback_weeks:
            raise ValueError("Minimum weeks must be at least two and within the lookback.")
