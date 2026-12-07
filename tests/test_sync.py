import csv
import io
import zipfile
from datetime import date, timedelta

import pytest
from garmin_personal_api import HttpError

from garmin_personal_sync.datasets import day_key, windows
from garmin_personal_sync.export import export
from garmin_personal_sync.store import Store
from garmin_personal_sync.sync import Gate, sync

TODAY = date(2026, 12, 7)


def days(a: date, b: date):
    d = a
    while d <= b:
        yield d
        d += timedelta(days=1)


def fit_zip(name="12345_ACTIVITY.fit", data=b".FIT-bytes"):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w") as z:
        z.writestr(name, data)
    return buf.getvalue()


class FakeClient:
    """Answers like the Personal API, per its OpenAPI schemas."""

    def __init__(self, first_day=date(2026, 11, 20)):
        self.first = first_day
        self.calls: list[tuple] = []
        self.token = "t0"
        self.fail_next: list[int] = []
        self.hint = False
        self.activities = [
            {"activityId": 101, "startTimeLocal": "2026-11-22 10:00:00",
             "activityType": {"typeKey": "road_biking"}, "activityName": "Ride",
             "distance": 42195.0, "duration": 5400.0, "movingDuration": 5200.0,
             "averageSpeed": 7.8, "averageHR": 141.0, "avgPower": 180.0},
            {"activityId": 102, "startTimeLocal": "2026-12-05 14:30:00",
             "activityType": {"typeKey": "other"}, "activityName": "Flight EIWT",
             "distance": 180000.0, "duration": 4500.0},
        ]

    def update_bearer_token(self, t):
        self.token = t

    def _hit(self, *call):
        self.calls.append(call)
        if self.fail_next:
            code = self.fail_next.pop(0)
            body = '{"count":101,"limit":100,"retryInSeconds":1}' if code == 429 and self.hint else ""
            raise HttpError(status_code=code, method="GET", url=str(call), response_text=body)

    def _span(self, a, b):
        return [d for d in days(a, b) if d >= self.first]

    def get_daily_summaries(self, a, b):
        self._hit("daily", a, b)
        return {"data": [{"calendarDate": d.isoformat(), "movement": {"steps": {"value": 8000 + d.day, "distanceInMeters": 6400.0}},
                          "heartRate": {"restingValue": 47, "minValue": 44, "maxValue": 150},
                          "stress": {"avgLevel": 25}, "bodyBattery": {"maxValue": 90, "minValue": 20},
                          "pulseOx": {"avgValue": 95.4}} for d in self._span(a, b)]}

    def get_daily_sleep_summaries(self, a, b):
        self._hit("sleep", a, b)
        return [{"calendarDate": d.isoformat(), "sleepTimeSeconds": 7 * 3600,
                 "deepSleepSeconds": 3600, "sleepScores": {"overall": {"value": 81}},
                 "sleepStartTimestampLocal": "2026-11-30T23:10:00.0"} for d in self._span(a, b)]

    def get_daily_hrv_summaries(self, a, b):
        self._hit("hrv", a, b)
        return {"hrvSummaries": [{"calendarDate": d.isoformat(), "lastNightAvg": 52,
                                  "weeklyAvg": 50, "status": "BALANCED"} for d in self._span(a, b)]}

    def get_daily_body_battery(self, a, b):
        self._hit("bb", a, b)
        return [{"date": d.isoformat(), "charged": 60, "drained": 55} for d in self._span(a, b)]

    def get_daily_stress(self, a, b):
        self._hit("stress", a, b)
        return [{"calendarDate": d.isoformat(), "values": {"overallStressLevel": 25}} for d in self._span(a, b)]

    def get_daily_steps(self, a, b):
        self._hit("steps", a, b)
        return [{"calendarDate": d.isoformat(), "totalSteps": 8000, "totalDistance": 6400} for d in self._span(a, b)]

    def get_daily_hydration(self, a, b):
        self._hit("hydration", a, b)
        return []

    def get_daily_vo2_max(self, a, b):
        self._hit("vo2", a, b)
        return [{"generic": {"calendarDate": "2026-11-25", "vo2MaxPreciseValue": 47.3},
                 "cycling": {"calendarDate": "2026-11-25", "vo2MaxValue": 48}}]

    def get(self, path, params=None):
        self._hit("get", path, tuple(sorted((params or {}).items())))
        if path.startswith("/weight-service/weight/all/"):
            return [{"calendarDate": "2026-11-24", "weight": 74.2, "bodyFat": 18.5,
                     "boneMass": 3100, "muscleMass": 33000, "timestampGMT": 1764000000000},
                    {"calendarDate": "2026-11-24", "weight": 73.9, "bodyFat": 18.4,
                     "timestampGMT": 1764040000000}]
        if path.startswith("/activitylist-service"):
            p = dict(params)
            acts = sorted(self.activities, key=lambda x: x["startTimeLocal"])
            if "startDate" in p:
                acts = [x for x in acts if p["startDate"] <= x["startTimeLocal"][:10] <= p["endDate"]]
            return acts[p["start"]: p["start"] + p["limit"]]
        raise AssertionError(path)

    def get_wellness_activity_summaries(self, a, b):
        self._hit("wellness", a, b)
        return []

    def get_daily_sleep(self, d):
        self._hit("sleep_detail", d)
        return {"calendarDate": d.isoformat(), "sleepTimeSeconds": 25000}

    def get_daily_heart_rate(self, d):
        self._hit("hr", d)
        return {"restingHeartRate": 47}

    def get_daily_hrv(self, d):
        self._hit("hrv_detail", d)
        return None

    def get_daily_spo2(self, d):
        self._hit("spo2", d)
        return {}

    def get_user_profile_settings(self):
        self._hit("profile")
        return {"timeZone": "Europe/Dublin"}

    def get_heart_rate_zones(self):
        self._hit("zones")
        return [{"sport": "DEFAULT", "maxHeartRateUsed": 183}]

    def get_fitness_age(self, d):
        self._hit("fitness_age", d)
        return [{"fitnessAge": 38}]

    def get_activity_types(self):
        self._hit("types")
        return [{"key": "road_biking", "parent": "cycling"}]

    def get_activity(self, aid):
        self._hit("activity", aid)
        return {"activityId": aid, "splitSummaries": []}

    def download_activity(self, aid):
        self._hit("download", aid)
        return fit_zip(f"{aid}_ACTIVITY.fit")


def gate(client, **kw):
    return Gate(client, sleep=lambda s: None, min_interval=0, **kw)


def test_windows_cover_range_exactly():
    w = list(windows(date(2026, 1, 1), date(2026, 3, 1), 28))
    assert w[0] == (date(2026, 1, 1), date(2026, 1, 28))
    assert w[-1][1] == date(2026, 3, 1)
    assert all((b - a).days < 28 for a, b in w)
    assert all(w[i + 1][0] - w[i][1] == timedelta(days=1) for i in range(len(w) - 1))


def test_day_key_forms():
    assert day_key("2026-12-01") == "2026-12-01"
    assert day_key({"date": "2026-12-01"}) == "2026-12-01"
    assert day_key(1764547200000) == "2025-12-01"
    assert day_key(None) is None


def test_first_sync_backfills_from_earliest_activity(tmp_path):
    c = FakeClient()
    store = Store(tmp_path)
    r = sync(gate(c), store, today=TODAY)
    assert store.history_start() == date(2026, 11, 22)
    assert store.days("sleep")[0] == "2026-11-22" and store.days("sleep")[-1] == "2026-12-07"
    assert store.get_day("hrv", "2026-12-01")["lastNightAvg"] == 52
    assert len(store.get_day("weight", "2026-11-24")) == 2
    assert store.get_day("vo2max", "2026-11-25")["cycling"]["vo2MaxValue"] == 48
    # intraday: 14 days back, empty answers not stored
    assert store.days("heart_rate")[0] == "2026-11-24"
    assert store.days("hrv_detail") == [] and store.days("spo2") == []
    acts = store.activities()
    assert [p.stem for p in acts] == ["101", "102"]
    assert (tmp_path / "activities/2026/101.fit").read_bytes() == b".FIT-bytes"
    assert (tmp_path / "activities/2026/101.detail.json").exists()
    assert (tmp_path / "static/heart_rate_zones.json").exists()
    assert r.written["activity_files"] == 2


def test_second_sync_is_incremental(tmp_path):
    c = FakeClient()
    store = Store(tmp_path)
    sync(gate(c), store, today=TODAY)
    c.calls.clear()
    r = sync(gate(c), store, today=TODAY + timedelta(days=1))
    sleep_calls = [x for x in c.calls if x[0] == "sleep"]
    assert sleep_calls == [("sleep", date(2026, 12, 5), date(2026, 12, 8))]
    assert not any(x[0] == "download" for x in c.calls), "files are not fetched twice"
    assert not any(x[0] == "activity" for x in c.calls), "details are not fetched twice"
    assert store.days("sleep")[-1] == "2026-12-08"
    assert r.written.get("sleep") == 1  # only the new day changed


def test_explicit_since_refetches_history(tmp_path):
    c = FakeClient(first_day=date(2026, 11, 1))
    store = Store(tmp_path)
    sync(gate(c), store, today=TODAY)
    sync(gate(c), store, today=TODAY, start=date(2026, 11, 1), only=["sleep"])
    assert store.days("sleep")[0] == "2026-11-01"
    assert store.history_start() == date(2026, 11, 1)


def test_gate_retries_429_and_refreshes_on_401(tmp_path):
    c = FakeClient()
    c.fail_next = [429, 503, 401]
    slept = []
    g = Gate(c, refresh_token=lambda: "t1", sleep=slept.append, min_interval=0, backoff=1)
    assert g(lambda cl: cl.get_user_profile_settings()) == {"timeZone": "Europe/Dublin"}
    assert c.token == "t1"
    assert slept == [1, 3]


def test_gate_gives_up_and_raises(tmp_path):
    c = FakeClient()
    c.fail_next = [429] * 10
    g = Gate(c, sleep=lambda s: None, min_interval=0, retries=2)
    with pytest.raises(HttpError):
        g(lambda cl: cl.get_user_profile_settings())


def test_gate_404_is_no_data():
    c = FakeClient()
    c.fail_next = [404]
    assert Gate(c, sleep=lambda s: None, min_interval=0)(lambda cl: cl.get_daily_sleep(TODAY)) is None


def test_zip_member_paths_are_not_trusted(tmp_path):
    c = FakeClient()
    c.download_activity = lambda aid: fit_zip("../../evil.fit")
    sync(gate(c), Store(tmp_path), today=TODAY, only=["activities"])
    assert not (tmp_path.parent / "evil.fit").exists()
    assert (tmp_path / "activities/2026/101.fit").exists()


def test_export_tables(tmp_path):
    store = Store(tmp_path)
    sync(gate(FakeClient()), store, today=TODAY)
    counts = export(store, tmp_path / "csv")
    assert counts == {"daily.csv": 16, "weight.csv": 2, "activities.csv": 2}
    daily = list(csv.DictReader(open(tmp_path / "csv/daily.csv")))
    d = next(r for r in daily if r["date"] == "2026-11-25")
    assert d["sleep_h"] == "7.0" and d["sleep_score"] == "81" and d["resting_hr"] == "47"
    assert d["steps"] == "8025"
    assert d["hrv_last_night_ms"] == "52" and d["vo2max"] == "47.3" and d["distance_km"] == "6.4"
    w = list(csv.DictReader(open(tmp_path / "csv/weight.csv")))
    assert w[0]["weight_kg"] == "74.2" and w[0]["bone_mass_kg"] == "3.1" and w[0]["body_fat_pct"] == "18.5"
    a = list(csv.DictReader(open(tmp_path / "csv/activities.csv")))
    assert a[0]["type"] == "road_biking" and a[0]["distance_km"] == "42.2" and a[0]["file"] == "101.fit"
    assert a[0]["avg_speed_kmh"] == "28.1"


def test_gate_waits_as_garmin_asks():
    c = FakeClient()
    c.hint = True
    c.fail_next = [429, 429]
    slept = []
    g = Gate(c, sleep=slept.append, min_interval=0, backoff=100)
    assert g(lambda cl: cl.get_user_profile_settings())
    assert slept == [2.0, 2.0]
