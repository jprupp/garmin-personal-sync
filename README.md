# garmin-personal-sync

Keep a complete, up-to-date copy of your own Garmin Connect data on your own
computer: sleep, HRV, resting heart rate, stress, Body Battery, pulse ox,
respiration, steps, VO2 max, every weigh-in from an Index scale, and every
activity with its original FIT file. It also exports tidy CSV tables.

It uses **Garmin's official [Personal API](https://developer.garmin.com/gc-developer-program/personal/personal-api/)**
(opened to all Garmin Connect users in October 2026) through Garmin's own
[Python client](https://github.com/garmin/connect-personal-api-python). There is
no password scraping, no unofficial login and no browser automation. You create
an API key in Garmin Connect, and the tool does the rest.

## Why this exists

Garmin's client is a thin wrapper: one call, one response. This tool turns it
into a mirror:

- **Backfills your whole history** on the first run, starting from your
  earliest activity, in windows sized to each endpoint's documented limit
  (365 days for daily summaries, 364 for weight, 31 for sleep, 28 for HRV,
  stress and steps).
- **Syncs incrementally** after that. Each run refetches the last few days,
  because Garmin keeps revising them as watches sync and overnight data
  settles. Unchanged files are left alone.
- **Downloads every activity's original file** once, unpacked as `<id>.fit`,
  plus the activity's summary and details.
- **Is polite and resilient.** Requests are spaced out, 429 and 5xx answers
  are retried with exponential backoff, an expired token is replaced once, and
  an interrupted run picks up where it stopped.
- **Stores plain JSON**, one file per data set per day, so nothing is locked
  in a database and `git`, `jq` and `grep` all work.

## Setup

1. **Create a Personal API key** while signed in to Garmin Connect on the web:
   <https://connect.garmin.com/app/settings/personalApiToken>. Accept the terms
   and choose an expiry (30 days to a year). Garmin emails you a week before it
   expires. The key is shown only once.
2. **Save it** where Garmin's client looks for it, readable only by you:

   ```shell
   mkdir -p ~/.config/garmin
   install -m 600 /dev/null ~/.config/garmin/connect-personal-api-key
   $EDITOR ~/.config/garmin/connect-personal-api-key   # paste the key, save
   ```

   The environment variable `GARMIN_PERSONAL_API_KEY` or `--api-key-file` also
   work.
3. **Install** (Python 3.12 or newer):

   ```shell
   python3 -m venv ~/.local/share/garmin-sync/venv
   ~/.local/share/garmin-sync/venv/bin/pip install git+https://github.com/jprupp/garmin-personal-sync
   ln -s ~/.local/share/garmin-sync/venv/bin/garmin-sync ~/.local/bin/
   ```

4. **Run it:**

   ```shell
   garmin-sync sync --export      # first run: the whole history; later: what's new
   garmin-sync status             # what's there
   ```

## Commands

| Command | What it does |
|---|---|
| `garmin-sync sync` | Bring the mirror up to date. The first run backfills from your earliest activity. |
| `garmin-sync sync --since 2020-01-01` | Refetch everything from a date, including intraday detail. |
| `garmin-sync sync --only sleep hrv weight` | Sync only some data sets. |
| `garmin-sync sync --export` | Sync, then write the CSV tables. |
| `garmin-sync export [--out DIR]` | Write `daily.csv`, `weight.csv` and `activities.csv`. |
| `garmin-sync status` | Days and files per data set, and how far each is synced. |
| `garmin-sync datasets` | List every data set. |

Options: `--data-dir` (default `~/.local/share/garmin-sync`), `--recheck-days`
(default 3), `--intraday-days` (default 14), `--interval` (seconds between
requests, default 0.65), `--no-files`, `-v` for progress.

## Data sets

| Name | Request size | Contents |
|---|---|---|
| `daily_summary` | 365 days | Steps, calories, resting/min/max heart rate, stress, Body Battery, respiration, pulse ox, intensity minutes |
| `sleep` | 31 days | Sleep stages, score, sleep window, SpO2, respiration, sleep stress |
| `hrv` | 28 days | Last-night and weekly HRV average, baseline, status |
| `body_battery` | 31 days | Charged, drained, the day's curve |
| `stress` | 28 days | Daily stress levels |
| `steps` | 28 days | Steps, distance, goal |
| `hydration` | 31 days | Water logged, sweat loss |
| `vo2max` | 31 days | VO2 max, generic and cycling |
| `weight` | 364 days | Every weigh-in: weight, BMI, body fat, body water, bone and muscle mass |
| `wellness_activity` | 31 days | Wellness activities |
| `sleep_detail` | 1 day | The full sleep record |
| `heart_rate` | 1 day | All-day heart rate curve |
| `hrv_detail` | 1 day | Overnight HRV readings |
| `spo2` | 1 day | Pulse ox readings and hourly averages |
| `activities` | 99 a page | Summaries, details and original FIT files |

Intraday data sets cost one request per day, so a first run fetches only the
last `--intraday-days` (14 by default). Use `--since` to go further back.

## Layout

```
~/.local/share/garmin-sync/
  days/<dataset>/<YYYY>/<YYYY-MM-DD>.json   one record (a list for weight) per day
  activities/<YYYY>/<id>.json               activity summary
  activities/<YYYY>/<id>.detail.json        details and splits
  activities/<YYYY>/<id>.fit                the original file
  static/                                   profile, heart rate zones, fitness age, activity types
  csv/                                      daily.csv, weight.csv, activities.csv
  state.json                                how far each data set is synced
```

The JSON is exactly what Garmin returned, so nothing is lost. The CSV tables
are a convenience view, in metric units: hours of sleep, milliseconds of HRV,
kilograms, kilometres, minutes.

## Running it every day

`contrib/` holds a systemd user service and timer that sync at 05:30 and
08:30 every morning:

```shell
cp contrib/garmin-sync.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now garmin-sync.timer
```

## What about Health Connect?

Garmin Connect on Android can write some data to Health Connect, but Health
Connect lives only on the phone, has no web API, and receives only a subset of
what Garmin records: no HRV status, Body Battery, stress or FIT files. The
Personal API reads the same data at its source, completely, from any computer,
so this tool doesn't use Health Connect.

## Limits

- Garmin allows **100 requests a minute** (its 429 answers say so:
  `{"limit":100,"retryInSeconds":1}`). Requests are spaced 0.65 s apart, and a
  429 waits as long as Garmin asks. A first backfill of two and a half years
  (about 450 activities with their FIT files) took 15 minutes and 1,300 requests.
- Access tokens last 24 hours and are renewed automatically from your key. The
  key itself expires on the date you chose; create a new one and replace the
  file.
- The Personal API is for your own data and personal use, under Garmin's
  terms, which you accept when you create the key.
- This project is not affiliated with or endorsed by Garmin.

## Development

```shell
python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'
.venv/bin/pytest
.venv/bin/ruff check .
```

The tests use a fake client whose answers follow the shapes in Garmin's
Personal API OpenAPI document, so they run offline.

## Licence

Apache License 2.0, like Garmin's client.
