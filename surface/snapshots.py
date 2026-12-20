"""Snapshot slots (A–H) of a page's values, kept between runs.

Stored as {control id of the snapshots control: {"A": {"controls": {id: value}, "cc": {"1": 0.5}}}}
in ~/Library/Application Support/ds-monitor/surface/snapshots.json. A page edit that moves
controls around can leave a slot pointing at controls that are gone: those are skipped.
"""

import json
import os
import threading
from pathlib import Path

SNAP_FILE = Path.home() / "Library" / "Application Support" / "ds-monitor" / "surface" / "snapshots.json"
LETTERS = "ABCDEFGH"


class Store:
    def __init__(self, path: Path | None = SNAP_FILE):
        self.path = Path(path) if path else None
        self._lock = threading.Lock()
        self._data = {}
        self.last = {}          # snapshots control id → slot letter last recalled (this run)
        if self.path and self.path.is_file():
            try:
                data = json.loads(self.path.read_text())
                if isinstance(data, dict):
                    self._data = {k: v for k, v in data.items() if isinstance(v, dict)}
            except (OSError, ValueError):
                pass

    def get(self, cid: str, slot: str) -> dict | None:
        with self._lock:
            return self._data.get(cid, {}).get(slot)

    def filled(self, cid: str, slots: int) -> list[bool]:
        with self._lock:
            have = self._data.get(cid, {})
            return [LETTERS[i] in have for i in range(slots)]

    def put(self, cid: str, slot: str, snap: dict):
        with self._lock:
            self._data.setdefault(cid, {})[slot] = snap
            self.last[cid] = slot
            self._save()

    def clear(self, cid: str, slot: str):
        with self._lock:
            self._data.get(cid, {}).pop(slot, None)
            if self.last.get(cid) == slot:
                self.last.pop(cid)
            self._save()

    def _save(self):
        if not self.path:
            return
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, indent=1))
        os.replace(tmp, self.path)
