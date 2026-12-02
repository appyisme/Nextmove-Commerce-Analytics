"""Promotion calendar shared by synthetic generation and forecasting."""

from datetime import date

FESTIVE_START = date(2025, 10, 10)
FESTIVE_END = date(2025, 10, 24)


def is_festive(day: date) -> bool:
    """Whether a day falls within the configured promotion window."""
    return FESTIVE_START <= day <= FESTIVE_END
