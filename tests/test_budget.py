from math import log1p

import pandas as pd
import pytest

from nextmove.budget import budget_shift, fit_curves


@pytest.fixture
def curves():
    rows = []
    for channel, slope, costs in [("website", 100, 0.25), ("amazon", 200, 0.50)]:
        for spend in [50, 100, 150]:
            revenue = 500 + slope * log1p(spend / 100)
            rows.append((channel, spend, revenue, revenue * (1 - costs) - spend))
    return fit_curves(pd.DataFrame(
        rows, columns=["channel", "ad_spend", "net_revenue", "contribution_margin"]
    ))


def test_curve_recovers_known_diminishing_returns(curves):
    curve = curves["website"]
    assert curve.intercept == pytest.approx(500)
    assert curve.slope == pytest.approx(100)
    assert curve.cost_share == pytest.approx(0.25)
    assert curve.revenue(100) - curve.revenue(50) > curve.revenue(150) - curve.revenue(100) > 0


def test_shift_conserves_spend_and_applies_cost_share(curves):
    result = budget_shift(curves, "website", "amazon", 50).set_index("channel")
    assert result["proposed_spend"].tolist() == [50, 150]
    assert result["proposed_spend"].sum() == result["baseline_spend"].sum()
    assert result.at["website", "revenue_change"] == pytest.approx(-28.768207)
    assert result.at["amazon", "revenue_change"] == pytest.approx(44.628710)
    assert result.at["website", "contribution_change"] == pytest.approx(28.423845)
    assert result.at["amazon", "contribution_change"] == pytest.approx(-27.685645)
    assert not result["outside_history"].any()


def test_transfer_flags_extrapolation_and_rejects_invalid_budget(curves):
    shift = budget_shift(curves, "website", "amazon", 100)
    assert shift["outside_history"].all()
    assert "extrapolations" in shift.attrs["model_limits"]
    assert not budget_shift(curves, "website", "amazon", 0)["revenue_change"].any()
    with pytest.raises(ValueError, match="baseline budget"):
        budget_shift(curves, "website", "amazon", 101)
