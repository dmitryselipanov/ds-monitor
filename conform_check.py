"""Does everything that says where a cue starts agree? Looked at twice, on different evidence.

After a save, for a cue on DS Scoring's New cut list: the project's start time, the timecode in the
Cue marker's name, the frame the new video shows at bar 1, and the list. After a finished stem export
in Mix/Prep: the start stamped in every WAV, the file names, the project as last saved, and the list.
A notification comes only when they differ, once per difference. Read only: nothing is written to a
project or a WAV, nothing opens.

    python3 conform_check.py cue.cpr 02:00:19:04 [old in]    prints what it reads and what it would say
    python3 conform_check.py "Mix/Prep/2m23 …" 02:00:19:04
"""

import hashlib
import json
import math
import mmap
import os
import re
import struct
import sys
import threading
import time
import urllib.parse
from collections import Counter
from fractions import Fraction
from pathlib import Path

from bwf_check import DEFAULT_RATE, RATES, normalize_rate, parse_wav, tc_string

QUIET_SECS = 120        # after the last save: a cue halfway through conforming is left alone
MAX_WAIT_SECS = 600     # but saving all the time doesn't put the check off for ever
NEAR_SECS = 60          # a time this close to the planned one belongs to the new cut (any hour)
STATE_PATH = Path.home() / ".ds-monitor-conform-check.json"

ONLINE_ONLY = 0x40000000  # macOS SF_DATALESS: opening such a file would download it
NAME_TC = re.compile(r"(?<!\d)(\d\d[.:]\d\d[.:]\d\d[.:]\d\d)(?!\d)")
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
                # A clip may begin before bar 1: a hair (2m24, moved there by hand) or a whole film.
                if not (-86400 < begin < 86400 and 0 < length < 86400 and 0 <= offset < 86400
                        and begin + length > 0 and offset - begin > 0.5):
                    continue        # the file's own start is at bar 1 (not trimmed yet), or not a video event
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


def read_stamps(wavs, rate: str = DEFAULT_RATE) -> list:
    """[(name, stamp, the name's timecode)] in frames. The stamp is a Fraction when it isn't on a
    frame, None when the file has none. Only headers are read; online-only files are left out."""
    nominal, real = RATES[rate]
    rows = []
    for wav in map(Path, wavs):
        if getattr(wav.stat(), "st_flags", 0) & ONLINE_ONLY:
            continue
        with open(wav, "rb") as f, mmap.mmap(f.fileno(), 0, access=mmap.ACCESS_READ) as d:
            info = parse_wav(d)
        stamp = None
        if info.time_reference is not None:
            stamp = Fraction(info.time_reference) * real / info.sample_rate
            stamp = int(stamp) if stamp.denominator == 1 else stamp
        named = NAME_TC.findall(wav.stem)
        rows.append((wav.name, stamp, frames(named[0], nominal) if len(named) == 1 else None))
    return rows


def export_problem(rows: list, start=None, planned=None, rate: str = DEFAULT_RATE):
    """What differs in a finished export, as text, or None. start: the project's as last saved."""
    nominal = RATES[rate][0]

    def tc(v):
        return tc_string(int(v) % (24 * 3600 * nominal), nominal)

    if not rows:
        return None
    stamps, names = Counter(r[1] for r in rows), Counter(r[2] for r in rows if r[2] is not None)
    if len(stamps) == 1 and len(names) <= 1 and isinstance(stamp := rows[0][1], int):
        name = next(iter(names), None)
        if name in (None, stamp) and start in (None, stamp):
            if planned in (None, stamp):
                return None
            return f"The stems are stamped {tc(stamp)}, the list says {tc(planned)}. If you set it by eye, yours stands."
        parts = [f"Stems stamped {tc(stamp)}"]
        parts += [f"{label} {tc(v)}" for label, v in
                  (("names", name), ("project as last saved", start), ("list", planned)) if v is not None]
        return ", ".join(parts)
    right = planned if planned is not None else names.most_common(1)[0][0] if names else None
    bad = [r for r in rows if not isinstance(r[1], int) or (r[2] is not None and r[2] != r[1])
           or (right is not None and r[1] != right)]
    if not bad:         # files without a timecode in their name beside others that have one
        return None
    name, stamp, named = bad[0]
    said = "has no start stamp" if stamp is None else f"is stamped {tc(stamp)}" + ("" if isinstance(stamp, int) else " and a bit")
    return (f"{len(bad)} of {len(rows)} WAVs don't agree. {name} {said}"
            + (f", its name says {tc(named)}" if named not in (None, stamp) else "")
            + (f", the list says {tc(planned)}" if planned is not None else "") + ".")


def planned_cue(data: dict, cue: str, episode=None):
    """The cue's row in the Worker's /monitor-conform answer, when it's on the New cut list."""
    rows = [c for c in data.get("cues") or [] if str(c.get("cue_number") or "").strip().lower() == cue
            and (episode is None or c.get("episode") is None or c["episode"] == episode)]
    return rows[0] if len(rows) == 1 and rows[0].get("new_in") else None


def stem_files(folder: Path, cue: str) -> list:
    """The export's WAVs; files named after another cue aren't part of it."""
    return sorted(p for p in Path(folder).iterdir()
                  if p.suffix.lower() == ".wav" and not p.name.startswith(".") and p.stat().st_size
                  and re.match(re.escape(cue) + r"(?![0-9a-z])", p.name, re.I))


class SaveCheck:
    """saved(path) after each save, exported(folder, project) after each finished export.
    fetch(project id) → /monitor-conform's answer; cue_of(path) →
    (cue number, episode); project_of(path) → {id, …}; notify(title, subtitle, body)."""

    def __init__(self, log, notify, fetch, cue_of, project_of, state_path=STATE_PATH,
                 quiet=QUIET_SECS, max_wait=MAX_WAIT_SECS):
        self.log, self.notify, self.fetch = log, notify, fetch
        self.cue_of, self.project_of = cue_of, project_of
        self.state_path, self.quiet, self.max_wait = Path(state_path), quiet, max_wait
        self.lock, self.running = threading.Lock(), threading.Lock()
        self.waiting = {}       # path -> (first save, timer)
        self.projects = {}      # (cue, episode) -> the .cpr saved last
        try:
            self.told = dict(json.loads(self.state_path.read_text()))
        except (OSError, ValueError, TypeError):
            self.told = {}      # path -> the difference last notified

    def saved(self, path):
        path, now = Path(path), time.monotonic()
        self.projects[self.cue_of(path)] = path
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
        shown = [None if t is None else tc_string(t, RATES[rate][0]) for t in (times["start"], times["marker"], planned)]
        self.log(f"[conform check] {path.name}: start {shown[0]}, marker {shown[1]}, list {shown[2]}, "
                 f"{len(times['videos'])} video clip(s) read")
        self._tell(path, f"{row['cue_number']} {row.get('title') or ''}".strip() + ": times differ",
                   describe(found, rate) if found else None)
        return found

    def _tell(self, path, title, text):
        """One notification per difference; one that went away and came back is told again."""
        key = str(path)
        if not text:
            self.log(f"[conform check] {path.name}: nothing to report")
            if self.told.pop(key, None):
                self._keep()
            return
        mark = hashlib.sha1(text.encode()).hexdigest()
        if self.told.get(key) != mark:
            self.log(f"[conform check] {path.name}: {text}")
            self.notify("DS Monitor", title, text)
            self.told[key] = mark
            self._keep()

    def exported(self, folder, project):
        """In the background: a finished export in a cue's Mix/Prep folder."""
        def work():
            try:
                with self.running:
                    self.check_export(folder, project)
            except Exception as e:
                self.log(f"[conform check] {Path(folder).name}: {type(e).__name__}: {e}")
        threading.Thread(target=work, daemon=True).start()

    def check_export(self, folder, project):
        """The text told (now or before), or None when all agrees."""
        folder = Path(folder)
        cue, episode = self.cue_of(folder / "stems.wav")
        if not cue:
            return None
        row, rate, planned = None, None, None
        if project and project.get("id"):
            try:
                data = self.fetch(project["id"])
                rate, row = normalize_rate(data.get("frame_rate")), planned_cue(data, cue, episode)
            except Exception as e:      # names and stamps can still be compared
                self.log(f"[conform check] {folder.name}: no answer from DS Scoring ({e})")
        rate = rate or DEFAULT_RATE
        if row:
            planned = frames(row["new_in"], RATES[rate][0])
        start, cpr = None, self.projects.get((cue, episode))
        if cpr and row:
            owner = self.project_of(cpr)
            if owner and owner.get("id") == project["id"]:
                start = read_times(cpr, cue, rate)["start"]
        rows = read_stamps(stem_files(folder, cue), rate)
        text = export_problem(rows, start, planned, rate)
        self._tell(folder, f"{folder.name}: check the stems' start", text)
        return text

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
    nominal = RATES[DEFAULT_RATE][0]
    if os.path.isdir(sys.argv[1]):
        r = read_stamps(stem_files(sys.argv[1], number))
        sys.exit(print(number, len(r), "WAVs |", export_problem(r, None, frames(sys.argv[2], nominal)) or "all agree"))
    t = read_times(sys.argv[1], number)
    result = compare(t, frames(sys.argv[2], nominal), frames(sys.argv[3], nominal) if len(sys.argv) == 4 else None)
    shown = [None if v is None else tc_string(v, nominal) for v in (t["start"], t["marker"], *t["videos"])]
    print(number, *shown, "|", describe(result) if result else "agrees, or not on the new cut yet")
