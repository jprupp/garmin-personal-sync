"""The local mirror: plain JSON files, one per data set per day.

Layout under the data directory:

    days/<dataset>/<YYYY>/<YYYY-MM-DD>.json   one record (or list) per day
    activities/<YYYY>/<id>.json               activity summary
    activities/<YYYY>/<id>.detail.json        activity details and splits
    activities/<YYYY>/<id>.fit                original file (or <id>_<name>)
    static/<name>.json                        profile, zones, fitness age
    state.json                                last day synced per data set
"""

from __future__ import annotations

import json
import os
import tempfile
from datetime import date
from pathlib import Path
from typing import Any

DEFAULT_DIR = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "garmin-sync"


def _dump(obj: Any) -> bytes:
    return (json.dumps(obj, indent=1, sort_keys=True, ensure_ascii=False) + "\n").encode()


def write_atomic(path: Path, data: bytes) -> bool:
    """Write data to path atomically. Returns False if the file already held it."""
    if path.exists() and path.read_bytes() == data:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=path.parent, prefix=".tmp-")
    try:
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        os.replace(tmp, path)
    except BaseException:
        Path(tmp).unlink(missing_ok=True)
        raise
    return True


class Store:
    def __init__(self, root: Path | str = DEFAULT_DIR) -> None:
        self.root = Path(root).expanduser()

    # days -----------------------------------------------------------------
    def day_path(self, dataset: str, day: str) -> Path:
        return self.root / "days" / dataset / day[:4] / f"{day}.json"

    def put_day(self, dataset: str, day: str, record: Any) -> bool:
        return write_atomic(self.day_path(dataset, day), _dump(record))

    def get_day(self, dataset: str, day: str) -> Any:
        p = self.day_path(dataset, day)
        return json.loads(p.read_text()) if p.exists() else None

    def days(self, dataset: str) -> list[str]:
        base = self.root / "days" / dataset
        if not base.exists():
            return []
        return sorted(p.stem for p in base.glob("*/*.json"))

    # activities -------------------------------------------------------------
    def activity_dir(self, start_local: str) -> Path:
        return self.root / "activities" / (start_local[:4] if start_local else "unknown")

    def activities(self) -> list[Path]:
        base = self.root / "activities"
        if not base.exists():
            return []
        return sorted(
            p for p in base.glob("*/*.json") if not p.name.endswith(".detail.json")
        )

    # static -----------------------------------------------------------------
    def put_static(self, name: str, obj: Any) -> bool:
        return write_atomic(self.root / "static" / f"{name}.json", _dump(obj))

    # state ------------------------------------------------------------------
    @property
    def state_path(self) -> Path:
        return self.root / "state.json"

    def state(self) -> dict[str, Any]:
        p = self.state_path
        return json.loads(p.read_text()) if p.exists() else {}

    def mark_synced(self, dataset: str, through: date) -> None:
        s = self.state()
        s.setdefault("synced_through", {})[dataset] = through.isoformat()
        write_atomic(self.state_path, _dump(s))

    def synced_through(self, dataset: str) -> date | None:
        v = self.state().get("synced_through", {}).get(dataset)
        return date.fromisoformat(v) if v else None

    def set_start(self, start: date) -> None:
        s = self.state()
        s["history_start"] = start.isoformat()
        write_atomic(self.state_path, _dump(s))

    def history_start(self) -> date | None:
        v = self.state().get("history_start")
        return date.fromisoformat(v) if v else None
