"""Incremental sync of the Garmin Connect Personal API into a Store."""

from __future__ import annotations

import io
import json
import logging
import time
import zipfile
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from datetime import date, timedelta
from pathlib import Path, PurePosixPath
from typing import Any

import requests
from garmin_personal_api import HttpError

from .datasets import DAILY_DATASETS, RANGE_DATASETS, windows
from .store import Store, _dump, write_atomic

log = logging.getLogger(__name__)

SEARCH = "/activitylist-service/activities/search/activities"
PAGE = 99  # the API's default and documented page size


class Gate:
    """Spaces requests out and retries the ones Garmin refuses for a while.

    Garmin allows 100 requests a minute, so requests are at least 0.65 s apart.
    On 429 it waits as long as Garmin's answer asks (retryInSeconds); other
    429s, 5xx and network errors are retried with exponential backoff;
    on 401 it asks for a fresh bearer token once. 404 means "no data".
    """

    def __init__(
        self,
        client: Any,
        *,
        refresh_token: Callable[[], str] | None = None,
        min_interval: float = 0.65,
        retries: int = 6,
        backoff: float = 5.0,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.monotonic,
    ) -> None:
        self.client = client
        self.refresh_token = refresh_token
        self.min_interval = min_interval
        self.retries = retries
        self.backoff = backoff
        self.sleep = sleep
        self.clock = clock
        self._last = -1e9
        self.requests = 0

    def __call__(self, fn: Callable[[Any], Any]) -> Any:
        refreshed = False
        for attempt in range(self.retries + 1):
            wait = self.min_interval - (self.clock() - self._last)
            if wait > 0:
                self.sleep(wait)
            self._last = self.clock()
            self.requests += 1
            try:
                return fn(self.client)
            except HttpError as e:
                if e.status_code == 404:
                    return None
                if e.status_code == 401 and self.refresh_token and not refreshed:
                    log.info("Bearer token refused; obtaining a new one")
                    self.client.update_bearer_token(self.refresh_token())
                    refreshed = True
                    continue
                if e.status_code != 429 and e.status_code < 500:
                    raise
                err: Exception = e
                hint = _retry_in(e.response_text)
                if hint is not None and attempt < self.retries:
                    log.info("Rate limited; waiting %.0f s as Garmin asks", hint + 1)
                    self.sleep(hint + 1)
                    continue
            except (requests.ConnectionError, requests.Timeout) as e:
                err = e
            if attempt == self.retries:
                raise err
            delay = self.backoff * 3**attempt
            log.warning("%s; retrying in %.0f s", err, delay)
            self.sleep(delay)
        raise AssertionError("unreachable")


def _retry_in(text: str) -> float | None:
    """Garmin's 429 body says how long to wait: {"limit":100,"retryInSeconds":1}."""
    try:
        v = json.loads(text).get("retryInSeconds")
    except (ValueError, AttributeError):
        return None
    return float(v) if isinstance(v, (int, float)) and 0 <= v <= 3600 else None


@dataclass
class Report:
    written: dict[str, int] = field(default_factory=dict)
    requests: int = 0

    def add(self, name: str, n: int = 1) -> None:
        self.written[name] = self.written.get(name, 0) + n


def earliest_activity_day(gate: Gate) -> date | None:
    first = gate(
        lambda c: c.get(SEARCH, params={"start": 0, "limit": 1, "sortOrder": "asc"})
    )
    if isinstance(first, list) and first:
        return date.fromisoformat(str(first[0].get("startTimeLocal"))[:10])
    return None


def _from(
    store: Store, name: str, history_start: date, recheck_days: int, today: date,
    force: bool = False,
) -> date:
    """First day to fetch: recheck the last few days, Garmin keeps updating them."""
    done = store.synced_through(name)
    if done is None or force:
        return history_start
    return max(history_start, min(done, today) - timedelta(days=recheck_days - 1))


def sync_ranges(
    gate: Gate, store: Store, report: Report, *, start: date, today: date,
    recheck_days: int, only: Iterable[str] | None = None, force: bool = False,
) -> None:
    only = set(only) if only else None
    for ds in RANGE_DATASETS:
        if only and ds.name not in only:
            continue
        a0 = _from(store, ds.name, start, recheck_days, today, force)
        for a, b in windows(a0, today, ds.max_days):
            resp = gate(lambda c, a=a, b=b, ds=ds: ds.fetch(c, a, b))
            for day, record in ds.split(resp).items():
                if store.put_day(ds.name, day, record):
                    report.add(ds.name)
            store.mark_synced(ds.name, b)
            log.info("%s synced through %s", ds.name, b)


def sync_daily(
    gate: Gate, store: Store, report: Report, *, start: date, today: date,
    recheck_days: int, only: Iterable[str] | None = None, force: bool = False,
) -> None:
    only = set(only) if only else None
    for ds in DAILY_DATASETS:
        if only and ds.name not in only:
            continue
        d = _from(store, ds.name, start, recheck_days, today, force)
        while d <= today:
            resp = gate(lambda c, d=d, ds=ds: ds.fetch(c, d))
            if resp not in (None, {}, []):
                if store.put_day(ds.name, d.isoformat(), resp):
                    report.add(ds.name)
            store.mark_synced(ds.name, d)
            d += timedelta(days=1)


def _has_original(folder: Path, activity_id: int) -> bool:
    if not folder.exists():
        return False
    for p in folder.iterdir():
        if p.name.startswith((f"{activity_id}.", f"{activity_id}_")) and p.suffix != ".json":
            return True
    return False


def _save_original(store_dir: Path, activity_id: int, blob: bytes) -> list[Path]:
    """Unpack the original-file ZIP: <id>.fit, or <id>_<name> for several files."""
    saved: list[Path] = []
    try:
        z = zipfile.ZipFile(io.BytesIO(blob))
    except zipfile.BadZipFile:
        p = store_dir / f"{activity_id}.fit"
        write_atomic(p, blob)
        return [p]
    members = [m for m in z.infolist() if not m.is_dir()]
    for m in members:
        name = PurePosixPath(m.filename).name  # never trust paths inside the zip
        suffix = PurePosixPath(name).suffix.lower() or ".bin"
        target = (
            store_dir / f"{activity_id}{suffix}"
            if len(members) == 1
            else store_dir / f"{activity_id}_{name}"
        )
        write_atomic(target, z.read(m))
        saved.append(target)
    return saved


def sync_activities(
    gate: Gate, store: Store, report: Report, *, start: date, today: date,
    recheck_days: int, files: bool = True, force: bool = False,
) -> None:
    a = _from(store, "activities", start, recheck_days, today, force)
    offset = 0
    while True:
        page = gate(
            lambda c, offset=offset: c.get(
                SEARCH,
                params={
                    "start": offset, "limit": PAGE, "sortOrder": "asc",
                    "startDate": a.isoformat(), "endDate": today.isoformat(),
                    "excludeChildren": "false",
                },
            )
        )
        page = page if isinstance(page, list) else []
        for act in page:
            aid = act.get("activityId")
            if aid is None:
                continue
            folder = store.activity_dir(str(act.get("startTimeLocal") or ""))
            summary = folder / f"{aid}.json"
            is_new = not summary.exists()
            if write_atomic(summary, _dump(act)):
                report.add("activities")
            detail = folder / f"{aid}.detail.json"
            if is_new or not detail.exists():
                d = gate(lambda c, aid=aid: c.get_activity(aid))
                if d is not None:
                    write_atomic(detail, _dump(d))
            if files and not _has_original(folder, aid):
                blob = gate(lambda c, aid=aid: c.download_activity(aid))
                if blob:
                    _save_original(folder, aid, blob)
                    report.add("activity_files")
        if len(page) < PAGE:
            break
        offset += PAGE
    store.mark_synced("activities", today)


def sync_static(gate: Gate, store: Store, report: Report, today: date) -> None:
    for name, fn in (
        ("profile_settings", lambda c: c.get_user_profile_settings()),
        ("heart_rate_zones", lambda c: c.get_heart_rate_zones()),
        ("fitness_age", lambda c: c.get_fitness_age(today)),
        ("activity_types", lambda c: c.get_activity_types()),
    ):
        v = gate(fn)
        if v is not None and store.put_static(name, v):
            report.add("static")


def sync(
    gate: Gate, store: Store, *, today: date, start: date | None = None,
    recheck_days: int = 3, intraday_days: int = 14, files: bool = True,
    only: Iterable[str] | None = None,
) -> Report:
    """Bring the mirror up to date. The first run backfills from `start`.

    Without `start`, the first run begins at your earliest activity (or a
    year ago if you have none); later runs continue from where they stopped.
    An explicit `start` refetches everything from that day.
    Intraday data sets are fetched one request per day, so they go back only
    `intraday_days` unless `start` is given explicitly.
    """
    report = Report()
    only = list(only) if only else None
    history_start = start or store.history_start()
    if history_start is None:
        history_start = earliest_activity_day(gate) or (today - timedelta(days=365))
    if store.history_start() is None or (start and start < store.history_start()):
        store.set_start(history_start)

    if only is None or "static" in only:
        sync_static(gate, store, report, today)
    force = start is not None
    sync_ranges(gate, store, report, start=history_start, today=today,
                recheck_days=recheck_days, only=only, force=force)
    intraday_start = start or max(history_start, today - timedelta(days=intraday_days - 1))
    sync_daily(gate, store, report, start=intraday_start, today=today,
               recheck_days=recheck_days, only=only, force=force)
    if only is None or "activities" in only:
        sync_activities(gate, store, report, start=history_start, today=today,
                        recheck_days=recheck_days, files=files, force=force)
    report.requests = gate.requests
    return report
