"""Track preset index → DS Scoring (Sounds page), through the Worker's /monitor-presets.

preset_watch.PresetWatcher calls changed(index) whenever its index changes; a thread of its own
sends the difference. The first send after DS Monitor starts is a full sync: every preset with a
new sync_id, then "finish" with the count, and the Worker removes rows of older syncs (only if
that many arrived). After that only changed and removed presets are sent. A failed send is
tried again at the next change, or after RETRY_SECONDS.

Needs DS_MONITOR_SECRET (the LaunchAgent plist already has it for the other Worker routes).
"""

from __future__ import annotations

import json
import os
import secrets
import threading
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import trackpreset as tp

URL = "https://ds-note-worker.drumadima.workers.dev/monitor-presets"
BATCH = 400
RETRY_SECONDS = 600


def row_for(path: str, e: dict, root: Path) -> dict:
    """The track_presets row for an index entry (see the migration in ds-scoring)."""
    meta = e.get("meta") or {}
    rel = Path(path).relative_to(root).as_posix()
    rating = meta.get("MediaRating")
    return {
        "path": rel, "file_name": Path(path).name, "track_type": e.get("type"),
        "kind": e.get("kind") if e.get("kind") in ("project", "developer", "loose") else None,
        "folder": e.get("folder"), "name": e.get("name"), "instrument": e.get("instrument"),
        "effects": list(e.get("effects") or [])[:60],
        "author": meta.get("MediaAuthor"), "project": meta.get("MediaProjectName"),
        "cue": meta.get("MediaTrackTitle"),
        "rating": rating if isinstance(rating, int) and 0 <= rating <= 5 else None,
        "category": meta.get("MusicalCategory"), "subcategory": meta.get("MusicalInstrument"),
        "style": meta.get("MusicalStyle"), "substyle": meta.get("MusicalSubStyle"),
        "character": meta.get("MusicalProperties"), "comment": meta.get("MediaComment"),
        "modified_at": datetime.fromtimestamp(e.get("mtime_ns", 0) / 1e9, timezone.utc).isoformat()
        if e.get("mtime_ns") else None,
    }


def _fingerprint(row: dict) -> str:
    return json.dumps(row, sort_keys=True, ensure_ascii=False)


class PresetSync:
    def __init__(self, log, root: Path, post=None, secret: str | None = None, url: str = URL):
        """post(body) -> dict sends one call (tests pass their own)."""
        self.log = log
        self.root = root
        self.secret = secret if secret is not None else os.environ.get("DS_MONITOR_SECRET", "").strip()
        self.url = url
        self.post = post or self._post
        self.sent: dict[str, str] | None = None     # rel path → fingerprint the Worker has; None: full sync due
        self.sync_id = secrets.token_hex(8)
        self.latest: dict | None = None
        self.wake = threading.Event()
        self.failed_at = 0.0

    def _post(self, body: dict) -> dict:
        req = urllib.request.Request(self.url, method="POST", data=json.dumps(body, ensure_ascii=False).encode(),
                                     headers={"Authorization": f"Bearer {self.secret}",
                                              "Content-Type": "application/json", "User-Agent": "ds-monitor"})
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")

    def changed(self, index: dict):
        """Called with the watcher's index after it changes (any thread)."""
        self.latest = {k: dict(v) for k, v in index.items()}
        self.wake.set()

    def push(self, index: dict) -> dict:
        """Send what the Worker lacks. Returns {"upserted", "removed", "full"}."""
        rows = {}
        for p, e in index.items():
            try:
                r = row_for(p, e, self.root)
            except ValueError:
                continue                    # outside the folder
            rows[r["path"]] = r
        full = self.sent is None
        prints = {k: _fingerprint(r) for k, r in rows.items()}
        if full:
            todo = list(rows)
            gone = []
        else:
            todo = [k for k, f in prints.items() if self.sent.get(k) != f]
            gone = [k for k in self.sent if k not in rows]
        for i in range(0, len(todo), BATCH):
            self.post({"sync_id": self.sync_id, "upsert": [rows[k] for k in todo[i:i + BATCH]]})
        for i in range(0, len(gone), BATCH):
            self.post({"sync_id": self.sync_id, "remove": gone[i:i + BATCH]})
        if full and rows:
            self.post({"sync_id": self.sync_id, "finish": len(rows)})
        self.sent = prints
        return {"upserted": len(todo), "removed": len(gone), "full": full}

    def run_forever(self):
        if not self.secret:
            self.log("[presets] DS_MONITOR_SECRET not set: presets aren't sent to DS Scoring")
            return
        while True:
            self.wake.wait(timeout=RETRY_SECONDS if self.failed_at else None)
            self.wake.clear()
            index = self.latest
            if index is None:
                continue
            try:
                n = self.push(index)
                self.failed_at = 0.0
                if n["upserted"] or n["removed"]:
                    self.log(f"[presets] DS Scoring: {'full sync, ' if n['full'] else ''}"
                             f"{n['upserted']} sent, {n['removed']} removed")
            except Exception as e:
                self.failed_at = time.time()
                self.log(f"[presets] DS Scoring sync failed (tried again later): {e}")
