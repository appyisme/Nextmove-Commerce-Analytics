"""Estimate weekly revenue and contribution changes from an illustrative budget transfer."""

from dataclasses import dataclass
from math import isfinite, log1p

import numpy as np
import pandas as pd

MODEL_LIMITS = (
    "Historical spend and revenue are correlated, including during promotions. "
    "This scenario cannot establish incremental ad impact. It assumes stable costs "
    "per rupee of revenue and no cross-channel effects. "
    "Estimates outside the observed spend range are extrapolations."
)


@dataclass(frozen=True)
class ChannelCurve:
    baseline_spend: float
    scale: float
    intercept: float
    slope: float
    cost_share: float
    min_spend: float
    max_spend: float

    def revenue(self, spend: float) -> float:
        """Evaluate the fitted log curve at weekly spend in rupees."""
        return self.intercept + self.slope * log1p(spend / self.scale)


def fit_curves(weekly: pd.DataFrame) -> dict[str, ChannelCurve]:
    """Fit one non-decreasing log curve per channel from weekly ROAS KPI rows."""
    curves = {}
    for channel, rows in weekly.groupby("channel"):
        spend = rows["ad_spend"].to_numpy(dtype=float)
        revenue = rows["net_revenue"].to_numpy(dtype=float)
        margin = rows["contribution_margin"].to_numpy(dtype=float)
        if not np.isfinite([spend, revenue, margin]).all() or (spend < 0).any():
            raise ValueError(f"{channel} has invalid weekly inputs.")
        if len(np.unique(spend)) < 2 or revenue.sum() <= 0:
            raise ValueError(f"{channel} needs varied spend and positive total revenue.")
        scale = float(np.median(spend[spend > 0]))
        log_spend = np.log1p(spend / scale)
        centred = log_spend - log_spend.mean()
        slope = max(0.0, float(centred @ (revenue - revenue.mean()) / (centred @ centred)))
        curves[channel] = ChannelCurve(
            baseline_spend=float(np.median(spend)),
            scale=scale,
            intercept=float(revenue.mean() - slope * log_spend.mean()),
            slope=slope,
            cost_share=float((revenue - spend - margin).sum() / revenue.sum()),
            min_spend=float(spend.min()),
            max_spend=float(spend.max()),
        )
    return curves


def budget_shift(
    curves: dict[str, ChannelCurve], source: str, destination: str, amount: float
) -> pd.DataFrame:
    """Return weekly scenario deltas per affected channel and mark extrapolation."""
    if source == destination or source not in curves or destination not in curves:
        raise ValueError("Select two different fitted channels.")
    if not isfinite(amount) or not 0 <= amount <= curves[source].baseline_spend:
        raise ValueError("Transfer must be between zero and the source channel's baseline budget.")

    rows = []
    for channel, change in ((source, -amount), (destination, amount)):
        curve = curves[channel]
        proposed = curve.baseline_spend + change
        revenue_change = curve.revenue(proposed) - curve.revenue(curve.baseline_spend)
        rows.append({
            "channel": channel,
            "baseline_spend": curve.baseline_spend,
            "proposed_spend": proposed,
            "revenue_change": revenue_change,
            "contribution_change": revenue_change * (1 - curve.cost_share) - change,
            "outside_history": not curve.min_spend <= proposed <= curve.max_spend,
        })
    result = pd.DataFrame(rows)
    result.attrs["model_limits"] = MODEL_LIMITS
    return result
