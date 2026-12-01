"""Recent activity for DS Monitor's menu and palette: short lines like "Sorted 19 tracks into
folders", picked out of the log as it's written (see() is called by monitor.log), kept for the
last 30 events and saved so they survive a restart."""

import json
import re
import threading
import time
from pathlib import Path

PATH = Path.home() / "Library" / "Caches" / "ds-monitor" / "activity.json"
KEEP = 30
_lock = threading.Lock()
_items: list[dict] = []

PATTERNS = [
    (r"\[sort\] Moved (\d+) in (\d+) s", lambda m: f"Sorted {m[1]} track{'s' if m[1] != '1' else ''} into folders ({m[2]} s)"),
    (r"\[data\] select in Cubase: (\d+) selected", lambda m: f"Ticked {m[1]} tracks in Import Tracks"),
    (r"\[mixdown\] published .* to Dropbox: (.+)$", lambda m: f"Mixdown published: {Path(m[1]).name}"),
    (r"\[video\] moved completed .* to Dropbox: (.+)$", lambda m: f"Video sent to Dropbox: {Path(m[1]).name}"),
    (r"\[takes\] (\S+) → (.+?) \((.+?),", lambda m: f"Take imported: {m[2]} ({m[3]})"),
    (r"\[stage\] (.+?): (.+?) → (\w+) \(", lambda m: f"{m[2]} → {m[3]}"),
    (r"\[xml\] slimmed (\S+)", lambda m: f"XML slimmed: {m[1]}"),
    (r"\[routing\] (.+): (routing OK|\d+ routing issues?)", lambda m: f"{m[1]}: {m[2]}"),
]
_compiled = [(re.compile(p), f) for p, f in PATTERNS]


def _load():
    global _items
    try:
        _items = json.loads(PATH.read_text())[-KEEP:]
    except Exception:
        _items = []


def _save():
    try:
        PATH.parent.mkdir(parents=True, exist_ok=True)
        PATH.write_text(json.dumps(_items[-KEEP:], ensure_ascii=False))
    except Exception:
        pass


def add(text: str, when: float | None = None):
    with _lock:
        _items.append({"t": when or time.time(), "text": text})
        del _items[:-KEEP]
        _save()


def see(line: str):
    """A log line: noted if it's one of the events above."""
    for rx, fmt in _compiled:
        m = rx.search(line)
        if m:
            try:
                add(fmt(m))
            except Exception:
                pass
            return


def recent(n: int = 5) -> list[dict]:
    with _lock:
        return list(reversed(_items[-n:]))


def ago(t: float, now: float | None = None) -> str:
    s = (now or time.time()) - t
    if s < 60:
        return "just now"
    if s < 3600:
        return f"{int(s // 60)} min ago"
    if s < 86400:
        return time.strftime("%H:%M", time.localtime(t))
    return time.strftime("%-d %b", time.localtime(t))


_load()
