"""Tidy CSV tables from the mirror, for spreadsheets, pandas or anything else.

    daily.csv       one row per day: sleep, HRV, resting HR, stress, Body Battery,
                    steps, respiration, pulse ox, VO2 max
    weight.csv      one row per weigh-in: weight, BMI, body fat, water, bone, muscle
    activities.csv  one row per activity: type, start, duration, distance, HR, power
"""

from __future__ import annotations

import csv
import json
from collections.abc import Iterable
from datetime import UTC
from pathlib import Path
from typing import Any

from .store import Store


def g(obj: Any, *path: str) -> Any:
    for k in path:
        if not isinstance(obj, dict):
            return None
        obj = obj.get(k)
    return obj


def _r(v: Any, nd: int = 1) -> Any:
    return round(v, nd) if isinstance(v, float) else v


def _h(seconds: Any) -> Any:
    return round(seconds / 3600, 2) if isinstance(seconds, (int, float)) else None


def _kg(value: Any) -> Any:
    """Kilograms. The spec says kg for weight and gives no unit for bone and
    muscle mass, which Garmin has historically sent in grams: anything above
    1,000 is taken as grams."""
    if not isinstance(value, (int, float)):
        return None
    return round(value / 1000 if value > 1000 else value, 2)


DAILY_COLUMNS = [
    "date",
    "sleep_h", "deep_h", "light_h", "rem_h", "awake_h", "sleep_score",
    "sleep_start", "sleep_end",
    "hrv_last_night_ms", "hrv_weekly_avg_ms", "hrv_status",
    "resting_hr", "min_hr", "max_hr",
    "stress_avg", "stress_max",
    "body_battery_max", "body_battery_min", "body_battery_charged", "body_battery_drained",
    "steps", "distance_km", "active_kcal", "total_kcal",
    "moderate_min", "vigorous_min",
    "respiration_avg", "spo2_avg", "spo2_min",
    "vo2max", "vo2max_cycling",
]


def daily_rows(store: Store) -> Iterable[dict[str, Any]]:
    days = sorted(
        set(store.days("daily_summary")) | set(store.days("sleep"))
        | set(store.days("hrv")) | set(store.days("vo2max"))
    )
    for day in days:
        s = store.get_day("daily_summary", day) or {}
        st = store.get_day("steps", day) or {}
        sl = store.get_day("sleep", day) or {}
        hrv = store.get_day("hrv", day) or {}
        vo2 = store.get_day("vo2max", day) or {}
        score = g(sl, "sleepScores", "overall", "value")
        yield {
            "date": day,
            "sleep_h": _h(sl.get("sleepTimeSeconds")),
            "deep_h": _h(sl.get("deepSleepSeconds")),
            "light_h": _h(sl.get("lightSleepSeconds")),
            "rem_h": _h(sl.get("remSleepSeconds")),
            "awake_h": _h(sl.get("awakeSleepSeconds")),
            "sleep_score": score,
            "sleep_start": _local(sl.get("sleepStartTimestampLocal")),
            "sleep_end": _local(sl.get("sleepEndTimestampLocal")),
            "hrv_last_night_ms": hrv.get("lastNightAvg"),
            "hrv_weekly_avg_ms": hrv.get("weeklyAvg"),
            "hrv_status": hrv.get("status"),
            "resting_hr": g(s, "heartRate", "restingValue"),
            "min_hr": g(s, "heartRate", "minValue"),
            "max_hr": g(s, "heartRate", "maxValue"),
            "stress_avg": g(s, "stress", "avgLevel"),
            "stress_max": g(s, "stress", "maxLevel"),
            "body_battery_max": g(s, "bodyBattery", "maxValue"),
            "body_battery_min": g(s, "bodyBattery", "minValue"),
            "body_battery_charged": g(s, "bodyBattery", "chargedValue"),
            "body_battery_drained": g(s, "bodyBattery", "drainedValue"),
            "steps": _value(g(s, "movement", "steps")) or st.get("totalSteps"),
            "distance_km": _km(g(s, "movement", "steps", "distanceInMeters") or st.get("totalDistance")),
            "active_kcal": g(s, "calories", "burnedActive"),
            "total_kcal": g(s, "calories", "burnedTotal"),
            "moderate_min": g(s, "intensityMinutes", "moderate"),
            "vigorous_min": g(s, "intensityMinutes", "vigorous"),
            "respiration_avg": _r(g(s, "respiration", "avgValue")),
            "spo2_avg": _r(g(s, "pulseOx", "avgValue")),
            "spo2_min": _r(g(s, "pulseOx", "minValue")),
            "vo2max": g(vo2, "generic", "vo2MaxPreciseValue") or g(vo2, "generic", "vo2MaxValue"),
            "vo2max_cycling": g(vo2, "cycling", "vo2MaxPreciseValue") or g(vo2, "cycling", "vo2MaxValue"),
        }


def _value(v: Any) -> Any:
    """Movement counts arrive as {"value": n, "goal": ..., "distanceInMeters": ...}
    (the spec documents a plain number)."""
    return v.get("value") if isinstance(v, dict) else v


def _km(m: Any) -> Any:
    return round(m / 1000, 2) if isinstance(m, (int, float)) else None


def _local(ts: Any) -> Any:
    """Garmin gives local timestamps as epoch milliseconds or ISO strings."""
    if isinstance(ts, (int, float)):
        from datetime import datetime

        return datetime.fromtimestamp(ts / 1000, tz=UTC).strftime("%Y-%m-%d %H:%M")
    if isinstance(ts, str):
        return ts.replace("T", " ")[:16]
    return None


WEIGHT_COLUMNS = [
    "date", "time_utc", "weight_kg", "bmi", "body_fat_pct", "body_water_pct",
    "bone_mass_kg", "muscle_mass_kg", "visceral_fat", "metabolic_age", "source",
]


def weight_rows(store: Store) -> Iterable[dict[str, Any]]:
    for day in store.days("weight"):
        entries = store.get_day("weight", day) or []
        for w in sorted(entries, key=lambda e: e.get("timestampGMT") or e.get("date") or 0):
            yield {
                "date": day,
                "time_utc": _local(w.get("timestampGMT") or w.get("date")),
                "weight_kg": _kg(w.get("weight")),
                "bmi": _r(w.get("bmi")),
                "body_fat_pct": _r(w.get("bodyFat")),
                "body_water_pct": _r(w.get("bodyWater")),
                "bone_mass_kg": _kg(w.get("boneMass")),
                "muscle_mass_kg": _kg(w.get("muscleMass")),
                "visceral_fat": w.get("visceralFat"),
                "metabolic_age": w.get("metabolicAge"),
                "source": w.get("sourceType"),
            }


ACTIVITY_COLUMNS = [
    "id", "start_local", "type", "name", "duration_min", "moving_min", "distance_km",
    "elevation_gain_m", "avg_speed_kmh", "avg_hr", "max_hr", "avg_power_w",
    "norm_power_w", "calories", "aerobic_te", "training_load", "file",
]


def activity_rows(store: Store) -> Iterable[dict[str, Any]]:
    for p in store.activities():
        a = json.loads(p.read_text())
        aid = a.get("activityId")
        original = next(
            (x.name for x in sorted(p.parent.glob(f"{aid}*"))
             if x.suffix != ".json"), None,
        )
        speed = a.get("averageSpeed")
        yield {
            "id": aid,
            "start_local": (a.get("startTimeLocal") or "")[:16],
            "type": g(a, "activityType", "typeKey") or (
                a.get("activityType") if isinstance(a.get("activityType"), str) else None),
            "name": a.get("activityName"),
            "duration_min": _min(a.get("duration")),
            "moving_min": _min(a.get("movingDuration")),
            "distance_km": _km(a.get("distance")),
            "elevation_gain_m": _r(a.get("elevationGain"), 0),
            "avg_speed_kmh": round(speed * 3.6, 1) if isinstance(speed, (int, float)) else None,
            "avg_hr": _r(a.get("averageHR"), 0),
            "max_hr": _r(a.get("maxHR"), 0),
            "avg_power_w": _r(a.get("avgPower"), 0),
            "norm_power_w": _r(a.get("normPower"), 0),
            "calories": _r(a.get("calories"), 0),
            "aerobic_te": _r(a.get("aerobicTrainingEffect")),
            "training_load": _r(a.get("activityTrainingLoad")),
            "file": original,
        }


def _min(s: Any) -> Any:
    return round(s / 60, 1) if isinstance(s, (int, float)) else None


def write_csv(path: Path, columns: list[str], rows: Iterable[dict[str, Any]]) -> int:
    path.parent.mkdir(parents=True, exist_ok=True)
    n = 0
    with path.open("w", newline="") as f:
        w = csv.DictWriter(f, fieldnames=columns)
        w.writeheader()
        for row in rows:
            w.writerow(row)
            n += 1
    return n


def export(store: Store, out: Path) -> dict[str, int]:
    return {
        "daily.csv": write_csv(out / "daily.csv", DAILY_COLUMNS, daily_rows(store)),
        "weight.csv": write_csv(out / "weight.csv", WEIGHT_COLUMNS, weight_rows(store)),
        "activities.csv": write_csv(out / "activities.csv", ACTIVITY_COLUMNS, activity_rows(store)),
    }
