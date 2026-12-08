"""Load the known promotion windows independently of evaluation labels."""

import csv
from datetime import date
from itertools import pairwise
from math import isfinite
from pathlib import Path
from typing import NamedTuple

DATA = Path(__file__).resolve().parents[1] / "data"
DEFAULT_PROMO_CALENDAR = DATA / "promo_calendar.csv"


class PromoWindow(NamedTuple):
    start: date
    end: date
    expected_multiplier: float | None


PromoCalendar = tuple[PromoWindow, ...]


def load_promo_calendar(path: Path = DEFAULT_PROMO_CALENDAR) -> PromoCalendar:
    """Read inclusive ISO date ranges from a promotion-calendar CSV."""
    with path.open(encoding="utf-8", newline="") as file:
        rows = csv.DictReader(file)
        required = {"start_date", "end_date"}
        if not required.issubset(rows.fieldnames or []):
            raise ValueError(f"{path} must have start_date and end_date columns.")
        windows = tuple(
            PromoWindow(
                date.fromisoformat(row["start_date"]),
                date.fromisoformat(row["end_date"]),
                float(row["expected_multiplier"]) if row.get("expected_multiplier") else None,
            )
            for row in rows
        )
    if any(window.start > window.end for window in windows):
        raise ValueError(f"{path} has a promotion whose end precedes its start.")
    if any(value is not None and (not isfinite(value) or value <= 0)
           for _, _, value in windows):
        raise ValueError(f"{path} promotion multipliers must be finite and positive.")
    ordered = sorted(windows, key=lambda window: window.start)
    if any(left.end >= right.start for left, right in pairwise(ordered)):
        raise ValueError(f"{path} has overlapping promotion windows.")
    return windows


def is_festive(day: date, calendar: PromoCalendar) -> bool:
    """Whether the day falls in any of the known promotion windows."""
    return any(window.start <= day <= window.end for window in calendar)


def expected_multiplier(day: date, calendar: PromoCalendar) -> float:
    """Get the scheduled uplift relative to an ordinary day's expectation."""
    for window in calendar:
        if window.start <= day <= window.end:
            if window.expected_multiplier is None:
                raise ValueError("V2 requires expected_multiplier for every promotion window.")
            return window.expected_multiplier
    return 1.0
