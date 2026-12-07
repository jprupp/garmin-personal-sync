"""garmin-sync: mirror your Garmin Connect data locally and export it as CSV."""

from __future__ import annotations

import argparse
import logging
import sys
from datetime import date
from pathlib import Path

from garmin_personal_api import (
    GarminPersonalApiClient,
    GarminPersonalApiError,
    PersonalApiAuthenticator,
    resolve_api_key,
)

from . import __version__
from .datasets import ALL_NAMES, DAILY_DATASETS, RANGE_DATASETS
from .export import export
from .store import DEFAULT_DIR, Store
from .sync import Gate, sync


def _connect(args: argparse.Namespace) -> Gate:
    key = resolve_api_key(key_file=args.api_key_file) if args.api_key_file else resolve_api_key()
    auth = PersonalApiAuthenticator()
    token = auth.obtain_token(key)
    client = GarminPersonalApiClient(token.access_token)
    return Gate(
        client,
        refresh_token=lambda: auth.obtain_token(key, force_refresh=True).access_token,
        min_interval=args.interval,
    )


def cmd_sync(args: argparse.Namespace) -> int:
    store = Store(args.data_dir)
    gate = _connect(args)
    report = sync(
        gate, store,
        today=date.fromisoformat(args.to) if args.to else date.today(),
        start=date.fromisoformat(args.since) if args.since else None,
        recheck_days=args.recheck_days,
        intraday_days=args.intraday_days,
        files=not args.no_files,
        only=args.only,
    )
    changed = ", ".join(f"{k} {v}" for k, v in sorted(report.written.items())) or "nothing new"
    print(f"{report.requests} requests; written: {changed}")
    if args.export:
        cmd_export(args)
    return 0


def cmd_export(args: argparse.Namespace) -> int:
    store = Store(args.data_dir)
    out = Path(args.out).expanduser() if getattr(args, "out", None) else store.root / "csv"
    for name, n in export(store, out).items():
        print(f"{out / name}: {n} rows")
    return 0


def cmd_status(args: argparse.Namespace) -> int:
    store = Store(args.data_dir)
    print(f"Data directory: {store.root}")
    print(f"History from:   {store.history_start() or '(not synced yet)'}")
    for name in ALL_NAMES:
        done = store.synced_through(name)
        n = len(store.activities()) if name == "activities" else len(store.days(name))
        print(f"  {name:<18} {n:>6} {'files' if name == 'activities' else 'days '}  through {done or '-'}")
    return 0


def cmd_datasets(_: argparse.Namespace) -> int:
    for ds in RANGE_DATASETS:
        print(f"{ds.name:<18} range, {ds.max_days:>3} days a request   {ds.description}")
    for dd in DAILY_DATASETS:
        print(f"{dd.name:<18} intraday, 1 day a request   {dd.description}")
    print(f"{'activities':<18} list + details + original FIT files")
    return 0


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="garmin-sync", description=__doc__)
    p.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    p.add_argument("--data-dir", default=str(DEFAULT_DIR),
                   help=f"where the mirror lives (default {DEFAULT_DIR})")
    p.add_argument("-v", "--verbose", action="count", default=0)
    sub = p.add_subparsers(dest="command", required=True)

    s = sub.add_parser("sync", help="bring the mirror up to date (first run backfills)")
    s.add_argument("--since", help="refetch everything from this day (YYYY-MM-DD)")
    s.add_argument("--to", help="last day to fetch (default today)")
    s.add_argument("--recheck-days", type=int, default=3,
                   help="days before the last sync to fetch again (default 3)")
    s.add_argument("--intraday-days", type=int, default=14,
                   help="how far back intraday detail goes on a first run (default 14)")
    s.add_argument("--only", nargs="+", choices=list(ALL_NAMES) + ["static"],
                   help="sync only these data sets")
    s.add_argument("--no-files", action="store_true", help="skip original activity files")
    s.add_argument("--interval", type=float, default=0.65,
                   help="minimum seconds between requests (default 0.65: Garmin allows 100 a minute)")
    s.add_argument("--api-key-file", help="file holding the Personal API key")
    s.add_argument("--export", action="store_true", help="write the CSV tables afterwards")
    s.add_argument("--out", help="CSV folder for --export (default <data-dir>/csv)")
    s.set_defaults(func=cmd_sync)

    e = sub.add_parser("export", help="write daily.csv, weight.csv and activities.csv")
    e.add_argument("--out", help="output folder (default <data-dir>/csv)")
    e.set_defaults(func=cmd_export)

    sub.add_parser("status", help="what has been synced").set_defaults(func=cmd_status)
    sub.add_parser("datasets", help="list the data sets").set_defaults(func=cmd_datasets)
    return p


def main(argv: list[str] | None = None) -> int:
    args = parser().parse_args(argv)
    logging.basicConfig(
        level=logging.WARNING - 10 * min(args.verbose, 2),
        format="%(levelname)s %(message)s",
    )
    try:
        return args.func(args)
    except GarminPersonalApiError as e:
        print(f"garmin-sync: {e}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        print("garmin-sync: interrupted; the next run continues where this one stopped",
              file=sys.stderr)
        return 130


if __name__ == "__main__":
    raise SystemExit(main())
