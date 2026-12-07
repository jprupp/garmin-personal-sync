"""What gets synced: every data set of the Garmin Connect Personal API.

Each data set says how to fetch a date window and how to split the response
into one record per calendar day. Range data sets are fetched in windows no
longer than the API's documented maximum; intraday data sets are fetched one
day at a time and are synced only for recent days by default.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, date
from typing import Any

Json = Any
Fetch = Callable[[Any, date, date], Json]


def day_key(value: Any) -> str | None:
    """Return YYYY-MM-DD from a Garmin date field (string, epoch ms or object)."""
    if value is None:
        return None
    if isinstance(value, str):
        return value[:10] if len(value) >= 10 else None
    if isinstance(value, (int, float)):
        from datetime import datetime

        return datetime.fromtimestamp(value / 1000, tz=UTC).date().isoformat()
    if isinstance(value, dict):
        for k in ("date", "calendarDate", "value"):
            if k in value:
                return day_key(value[k])
    return None


def _items(response: Json, container: str | None) -> list[Any]:
    if response is None:
        return []
    if container:
        response = response.get(container) if isinstance(response, dict) else None
    return response if isinstance(response, list) else []


def by_field(container: str | None, field: str, multi: bool = False):
    """Split a list response into {day: record} (or {day: [records]})."""

    def split(response: Json) -> dict[str, Any]:
        out: dict[str, Any] = defaultdict(list) if multi else {}
        for item in _items(response, container):
            if not isinstance(item, dict):
                continue
            day = day_key(item.get(field))
            if day is None:
                continue
            if multi:
                out[day].append(item)
            else:
                out[day] = item
        return dict(out)

    return split


def split_vo2max(response: Json) -> dict[str, Any]:
    """VO2 max comes as [{generic: {...}, cycling: {...}}]; keep each sport per day."""
    out: dict[str, dict[str, Any]] = defaultdict(dict)
    for item in _items(response, None):
        if not isinstance(item, dict):
            continue
        for sport, value in item.items():
            if isinstance(value, dict):
                day = day_key(value.get("calendarDate"))
                if day:
                    out[day][sport] = value
    return dict(out)


@dataclass(frozen=True)
class RangeDataset:
    name: str
    max_days: int
    fetch: Fetch
    split: Callable[[Json], dict[str, Any]]
    description: str


@dataclass(frozen=True)
class DailyDataset:
    """Fetched one calendar day per request (intraday detail)."""

    name: str
    fetch: Callable[[Any, date], Json]
    description: str


def _iso(d: date) -> str:
    return d.isoformat()


RANGE_DATASETS: tuple[RangeDataset, ...] = (
    RangeDataset(
        "daily_summary", 365,
        lambda c, a, b: c.get_daily_summaries(a, b),
        by_field("data", "calendarDate"),
        "Steps, calories, heart rate, stress, Body Battery, respiration, pulse ox",
    ),
    RangeDataset(
        "sleep", 31,
        lambda c, a, b: c.get_daily_sleep_summaries(a, b),
        by_field(None, "calendarDate"),
        "Nightly sleep: stages, score, SpO2, respiration, sleep stress",
    ),
    RangeDataset(
        "hrv", 28,
        lambda c, a, b: c.get_daily_hrv_summaries(a, b),
        by_field("hrvSummaries", "calendarDate"),
        "Overnight HRV: last-night average, weekly average, baseline, status",
    ),
    RangeDataset(
        "body_battery", 31,
        lambda c, a, b: c.get_daily_body_battery(a, b),
        by_field(None, "date"),
        "Body Battery charged, drained and the day's curve",
    ),
    RangeDataset(
        "stress", 28,
        lambda c, a, b: c.get_daily_stress(a, b),
        by_field(None, "calendarDate"),
        "Daily stress levels",
    ),
    RangeDataset(
        "steps", 28,
        lambda c, a, b: c.get_daily_steps(a, b),
        by_field(None, "calendarDate"),
        "Daily steps, distance and goal",
    ),
    RangeDataset(
        "hydration", 31,
        lambda c, a, b: c.get_daily_hydration(a, b),
        by_field(None, "calendarDate"),
        "Water logged and sweat loss",
    ),
    RangeDataset(
        "vo2max", 31,
        lambda c, a, b: c.get_daily_vo2_max(a, b),
        split_vo2max,
        "VO2 max, generic and cycling",
    ),
    RangeDataset(
        "weight", 364,
        lambda c, a, b: c.get(f"/weight-service/weight/all/{_iso(a)}/{_iso(b)}"),
        by_field(None, "calendarDate", multi=True),
        "Every weigh-in: weight, BMI, body fat, water, bone and muscle mass (Index scale)",
    ),
    RangeDataset(
        "wellness_activity", 31,
        lambda c, a, b: c.get_wellness_activity_summaries(a, b),
        by_field(None, "calendarDate", multi=True),
        "Wellness activities (breathwork, meditation and the like)",
    ),
)

DAILY_DATASETS: tuple[DailyDataset, ...] = (
    DailyDataset(
        "sleep_detail", lambda c, d: c.get_daily_sleep(d),
        "Full sleep record for the night",
    ),
    DailyDataset(
        "heart_rate", lambda c, d: c.get_daily_heart_rate(d),
        "All-day heart rate curve, resting heart rate",
    ),
    DailyDataset(
        "hrv_detail", lambda c, d: c.get_daily_hrv(d),
        "Overnight HRV readings",
    ),
    DailyDataset(
        "spo2", lambda c, d: c.get_daily_spo2(d),
        "Pulse ox readings and hourly averages",
    ),
)

ALL_NAMES: tuple[str, ...] = (
    tuple(d.name for d in RANGE_DATASETS)
    + tuple(d.name for d in DAILY_DATASETS)
    + ("activities",)
)


def windows(start: date, end: date, max_days: int) -> Iterable[tuple[date, date]]:
    """Inclusive windows covering start..end, each at most max_days long."""
    from datetime import timedelta

    a = start
    while a <= end:
        b = min(end, a + timedelta(days=max_days - 1))
        yield a, b
        a = b + timedelta(days=1)
