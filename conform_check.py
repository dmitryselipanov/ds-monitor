"""After a cue on DS Scoring's New cut list is saved: do its times agree?

Four things say where a cue starts: the project's start time, the timecode in the Cue marker's name,
the frame the new video shows at bar 1, and the list. A notification comes only when they differ,
once per difference. Read only: the saved .cpr is read, nothing is written to it, nothing opens.

    python3 conform_check.py cue.cpr 02:00:19:04 [old in]    prints what it reads and what it would say
"""

import hashlib
import json
import math
import mmap
import re
import struct
import sys
import threading
import time
import urllib.parse
from pathlib import Path

from bwf_check import DEFAULT_RATE, RATES, normalize_rate, tc_string

QUIET_SECS = 120        # after the last save: a cue halfway through conforming is left alone
MAX_WAIT_SECS = 600     # but saving all the time doesn't put the check off for ever
NEAR_SECS = 60          # a time this close to the planned one belongs to the new cut (any hour)
STATE_PATH = Path.home() / ".ds-monitor-conform-check.json"

TC = re.compile(r"^(\d\d)[:.](\d\d)[:.](\d\d)[:.](\d\d)$")
# A video track: its name, then its first event (start, length, offset into the file, in seconds).
VIDEO_TRACK = re.compile(
    rb"\x00\xef\xbb\xbf\x00\x00\x00\x01\x3f\xf0\x00{6}\x00\x00[\x00-\xff]{2}"
    rb"(?:\xff\xff\xff\xff\x00\x00\x00\x0cMVideoEvent\x00\x00\x00|[\x80-\xff][\x00-\xff]{3})"
    rb"\x00\x00[\x00-\xff]{2}\x00\x00([\x00-\xff]{24})")
VIDEO_AREA = 2_000_000  # the video tracks sit together, right after the first one


def frames(text, nominal: int):
    """"02:00:19:04" (or with dots) as a frame count, or None."""
    m = TC.match(str(text or "").strip())
    if not m:
        return None
    h, mi, s, f = map(int, m.groups())
    return ((h * 60 + mi) * 60 + s) * nominal + f if h < 24 and mi < 60 and s < 60 and f < nominal else None


def read_times(cpr, cue: str, rate: str = DEFAULT_RATE) -> dict:
    """{start, marker, videos} of a saved project, in frames. start and marker are None if they can't
    be read for certain; videos holds the whole frame of its file each video track shows at bar 1."""
    nominal, real = RATES[rate]
    real = float(real)
    with open(cpr, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as d:
        start = None
        at = d.rfind(b"PArrangeSetup")
        if at >= 0 and at + 28 <= len(d):
            exact = struct.unpack(">d", d[at + 20:at + 28])[0] * real
            if 0 <= exact < 24 * 3600 * nominal and abs(exact - round(exact)) < 0.05:
                start = round(exact)
        found = {m.group(1) for m in re.finditer(
            rb"(?i)" + re.escape(cue.encode()) + rb"(?![0-9a-z])[^\x00-\x1f]{0,120}?"
            rb"(\d\d[:.]\d\d[:.]\d\d[:.]\d\d)\x00", d)}
        marker = frames(found.pop().decode(), nominal) if len(found) == 1 else None
        videos = []
        first = d.find(b"MVideoTrackEvent")
        if first >= 0:
            for m in VIDEO_TRACK.finditer(d[first:first + VIDEO_AREA]):
                begin, length, offset = struct.unpack(">3d", m.group(1))
                if not (0 <= begin < 86400 and 0 < length < 86400 and 0.5 < offset < 86400):
                    continue        # not trimmed yet, or not a video event
                videos.append(math.floor((offset - begin) * real + 0.001))
    return {"start": start, "marker": marker, "videos": videos}


def compare(times: dict, planned: int, old, rate: str = DEFAULT_RATE):
    """What differs, as {start, marker, video, list} in frames, or None.

    The video's hour isn't known from its file, so it's compared within the hour. A hand-made cut
    sits up to a frame off, so one frame there says nothing. None as well for a cue still on the
    old cut, or whose start is still the whole hour used to find the place in the film."""
    nominal = RATES[rate][0]
    hour, near = 3600 * nominal, NEAR_SECS * nominal

    def apart(a, b):
        return (a - b + hour // 2) % hour - hour // 2

    start, marker = times["start"], times["marker"]
    if start is None or (start % hour == 0 and start != planned):
        return None
    moves = old is not None and abs(apart(old, planned)) > 1

    def new(t):     # already the new cut's time, as far as can be told
        return t is not None and t != old and abs(apart(t, planned)) <= near

    if start != planned and not new(start) and not new(marker):
        return None
    cuts = [v for v in times["videos"] if abs(apart(v, planned)) <= near and not (moves and abs(apart(v, old)) <= 1)]
    video = None
    if cuts:
        video = start + min((apart(v, start) for v in cuts), key=abs)
    differs = start != planned or (marker is not None and marker != start) or \
        (video is not None and abs(video - start) > 1)
    return {"start": start, "marker": marker, "video": video, "list": planned} if differs else None


def describe(found: dict, rate: str = DEFAULT_RATE) -> str:
    nominal = RATES[rate][0]

    def tc(key):
        return tc_string(found[key] % (24 * 3600 * nominal), nominal)

    start = found["start"]
    if found["marker"] in (None, start) and (found["video"] is None or abs(found["video"] - start) <= 1):
        return f"The project starts at {tc('start')}, the list says {tc('list')}. If you set it by eye, yours stands."
    parts = [f"project start {tc('start')}"]
    if found["marker"] is not None:
        parts.append(f"marker {tc('marker')}")
    if found["video"] is not None:
        parts.append(f"video cut {tc('video')}")
    text = ", ".join(parts + [f"list {tc('list')}"])
    return text[0].upper() + text[1:]


def planned_cue(data: dict, cue: str, episode=None):
    """The cue's row in the Worker's /monitor-conform answer, when it's on the New cut list."""
    rows = [c for c in data.get("cues") or [] if str(c.get("cue_number") or "").strip().lower() == cue
            and (episode is None or c.get("episode") is None or c["episode"] == episode)]
    return rows[0] if len(rows) == 1 and rows[0].get("new_in") else None


class SaveCheck:
    """saved(path) after each save. fetch(project id) → /monitor-conform's answer; cue_of(path) →
    (cue number, episode); project_of(path) → {id, …}; notify(title, subtitle, body)."""

    def __init__(self, log, notify, fetch, cue_of, project_of, state_path=STATE_PATH,
                 quiet=QUIET_SECS, max_wait=MAX_WAIT_SECS):
        self.log, self.notify, self.fetch = log, notify, fetch
        self.cue_of, self.project_of = cue_of, project_of
        self.state_path, self.quiet, self.max_wait = Path(state_path), quiet, max_wait
        self.lock, self.running = threading.Lock(), threading.Lock()
        self.waiting = {}       # path -> (first save, timer)
        try:
            self.told = dict(json.loads(self.state_path.read_text()))
        except (OSError, ValueError, TypeError):
            self.told = {}      # path -> the difference last notified

    def saved(self, path):
        path, now = Path(path), time.monotonic()
        with self.lock:
            first, timer = self.waiting.get(path, (now, None))
            if timer:
                timer.cancel()
            timer = threading.Timer(max(0, min(self.quiet, first + self.max_wait - now)), self._due, (path,))
            timer.daemon = True
            self.waiting[path] = (first, timer)
            timer.start()

    def _due(self, path):
        with self.lock:
            self.waiting.pop(path, None)
        try:
            with self.running:
                self.check(path)
        except Exception as e:
            self.log(f"[conform check] {path.name}: {type(e).__name__}: {e}")

    def check(self, path):
        """The difference found (told or not), or None."""
        path = Path(path)
        cue, episode = self.cue_of(path)
        project = self.project_of(path) if cue else None
        if not project or not project.get("id"):
            return None
        data = self.fetch(project["id"])
        row = planned_cue(data, cue, episode)
        if not row:
            return None
        rate = normalize_rate(data.get("frame_rate"))
        planned = frames(row["new_in"], RATES[rate][0]) if rate else None
        if planned is None:
            return None
        before = path.stat()
        times = read_times(path, cue, rate)
        after = path.stat()
        if (before.st_mtime_ns, before.st_size) != (after.st_mtime_ns, after.st_size):
            self.saved(path)    # saved again while it was read
            return None
        found = compare(times, planned, frames(row.get("old_in"), RATES[rate][0]), rate)
        key = str(path)
        if not found:
            if self.told.pop(key, None):
                self._keep()
            return None
        mark = hashlib.sha1(json.dumps(found, sort_keys=True).encode()).hexdigest()
        if self.told.get(key) != mark:
            text = describe(found, rate)
            self.log(f"[conform check] {path.stem}: {text}")
            self.notify("DS Monitor", f"{row['cue_number']} {row.get('title') or ''}".strip() + ": times differ", text)
            self.told[key] = mark
            self._keep()
        return found

    def _keep(self):
        try:
            self.state_path.write_text(json.dumps(self.told))
        except OSError as e:
            self.log(f"[conform check] couldn't save what was told: {e}")


def scoring_fetch(project_id: str) -> dict:
    from conform import worker
    return worker("/monitor-conform?project=" + urllib.parse.quote(project_id))


if __name__ == "__main__":
    if len(sys.argv) not in (3, 4):
        sys.exit(__doc__)
    number = re.match(r"\w+", Path(sys.argv[1]).name).group()
    t = read_times(sys.argv[1], number)
    nominal = RATES[DEFAULT_RATE][0]
    result = compare(t, frames(sys.argv[2], nominal), frames(sys.argv[3], nominal) if len(sys.argv) == 4 else None)
    shown = [None if v is None else tc_string(v, nominal) for v in (t["start"], t["marker"], *t["videos"])]
    print(number, *shown, "|", describe(result) if result else "agrees, or not on the new cut yet")
