"""DS Scoring → Eclectic: cue markers, director notes, and the notes on the cue under the playhead.

DS Scoring keeps each cue's In/Out timecode (current version) and the notes on it. DS Monitor reads
them through the Worker (GET /monitor-cue-sheet, /monitor-cue-notes, behind DS_MONITOR_SECRET),
because cues and notes are hidden from the anon key. Eclectic has no project timecode offset in its
API, so "where the project starts" (the timecode at 0.0) is worked out, in this order:

1. what was set on the iPad for this project,
2. a cue project (the .kproj, or its folder, named after one cue): the cue's In TC sits at bar 1
   (changeable on the iPad). Worked out on every run, so a re-spotted cue stays at bar 1
3. cue markers already in the project whose cue number DS Scoring knows: In TC − marker start,
4. the hour the earliest cue's In TC is in (01:00:00:00 for a picture that starts at hour 1).

DS Scoring's In TC is the cue's bar 1, the start of the file: the Cubase cycle-marker convention
"{cue} {title} V1.1 HH.MM.SS.FF" names the file after it, 4 bars of count-in follow, and the music
starts at bar 5. Cue markers go on the marker track named Cue/Cues (made when there is none), one
range marker per cue named that way, from In to Out (or In + duration), so Eclectic's export with
the Range Name tag names each file the same. The version is the one already in the marker's title
(bump it there), else DS Scoring's current version. A marker already there for the cue is moved and
renamed to match; nothing else on the track is touched and no marker is deleted.

Director notes (DS Scoring's Delivery view, not yet resolved) go on a "Director" marker track as
point markers at the note's time in the cue. Only markers this made are kept in step: a note that
was resolved since takes its marker away; a marker the user renamed is left alone.
"""

import json
import re
import statistics
import threading
import time
from pathlib import Path

STORE = Path.home() / "Library" / "Application Support" / "ds-monitor" / "surface" / "scoring-link.json"
CUE_NUMBER = re.compile(r"^\s*(\d{1,3}m(?:\d{1,3}[a-z]?|[a-z]))\b", re.I)
EPISODE = re.compile(r"(?:^|[^a-z])(?:ep|episode)\s*0*(\d{1,3})(?![0-9])", re.I)
CUE_TRACKS = ("cue", "cues")
DIRECTOR_TRACK = "Director"
EPS = 1e-4                      # whole notes: markers this close count as the same place
NOTES_TTL = 30                  # seconds before the cue's notes are read again
DIRECTOR_COLOR = "#ff6b81"
CUE_BAR = 1                     # in a cue project the cue's In TC (its bar 1) sits here
PREROLL_BARS = 4                # the music starts 4 bars into a cue marker (count-in)
PREROLL = 4.0                   # those 4 bars in whole notes when they're 4/4
VERSION = re.compile(r"(?:^|\s)(V\d+(?:\.\d+)*)(?=\s|$)", re.I)


# timecode ------------------------------------------------------------------------------------------
def rates(frame_rate) -> tuple[int, float]:
    """(frames counted per timecode second, real frames per second) for DS Scoring's frame_rate text.
    23.976 counts 24 frames to the timecode second but runs 0.1% slow, so its frames are 1001/24000 s."""
    text = str(frame_rate or "").lower().replace("df", "").replace("ndf", "").strip()
    try:
        f = float(text)
    except ValueError:
        f = 24.0
    nominal = int(round(f)) or 24
    real = nominal * 1000 / 1001 if abs(f - nominal) > 0.01 else float(nominal)
    return nominal, real


def tc_frames(tc, nominal: int):
    """Frames from 00:00:00:00 for "HH:MM:SS:FF" (";" for drop frame is read the same), or None."""
    parts = re.split(r"[:;.,]", str(tc or "").strip())
    if len(parts) not in (3, 4) or not all(p.isdigit() for p in parts):
        return None
    h, m, s = (int(p) for p in parts[:3])
    f = int(parts[3]) if len(parts) == 4 else 0
    if m > 59 or s > 59 or f >= nominal:
        return None
    return ((h * 60 + m) * 60 + s) * nominal + f


def frames_tc(frames: int, nominal: int) -> str:
    frames = max(0, int(frames))
    f, s = frames % nominal, frames // nominal
    return f"{s // 3600:02d}:{s // 60 % 60:02d}:{s % 60:02d}:{f:02d}"


def duration_secs(text):
    """DS Scoring's duration ("0:52", "00:00:52", "52") in seconds, or None."""
    parts = str(text or "").strip().split(":")
    try:
        nums = [float(p) for p in parts if p != ""]
    except ValueError:
        return None
    if not nums or len(nums) > 3:
        return None
    out = 0.0
    for n in nums:
        out = out * 60 + n
    return out or None


def cue_number(title):
    m = CUE_NUMBER.match(str(title or ""))
    return m.group(1).lower() if m else None


def episode_of(path_or_name):
    m = EPISODE.search(str(path_or_name or ""))
    return int(m.group(1)) if m else None


# the plan ------------------------------------------------------------------------------------------
def cue_places(cues, start_frames, nominal, real):
    """{cue number: (start secs, end secs or None, row)} from the project start, for cues with an In TC
    at or after it."""
    out = {}
    for c in cues:
        f = tc_frames(c.get("in_tc"), nominal)
        num = str(c.get("cue_number") or "").lower()
        if f is None or not num or f < start_frames:
            continue
        start = (f - start_frames) / real
        end = None
        fo = tc_frames(c.get("out_tc"), nominal)
        if fo is not None and fo > f:
            end = (fo - start_frames) / real
        elif duration_secs(c.get("duration")):
            end = start + duration_secs(c.get("duration"))
        out[num] = (start, end, c)
    return out


def start_from_markers(cues, markers, nominal, real):
    """Project start (frames) that puts DS Scoring's In TCs where this project's cue markers already
    are, or None. markers: [(cue number, start secs)]. The median, so one misplaced marker can't
    move the rest."""
    by = {str(c.get("cue_number") or "").lower(): c for c in cues}
    guesses = []
    for num, secs in markers:
        c = by.get(num)
        f = tc_frames(c.get("in_tc"), nominal) if c else None
        if f is not None:
            guesses.append(f - secs * real)
    if not guesses:
        return None
    return int(round(statistics.median(guesses)))


def start_from_cues(cues, nominal):
    """The hour the earliest In TC is in, as frames (01:00:00:00 for a picture starting at hour 1)."""
    fs = [f for f in (tc_frames(c.get("in_tc"), nominal) for c in cues) if f is not None]
    if not fs:
        return None
    hour = 3600 * nominal
    return (min(fs) // hour) * hour


def version_of(title):
    """The version tag in a marker title ("V1.2"), or None."""
    m = VERSION.search(str(title or ""))
    return m.group(1).upper() if m else None


def marker_title(c, version=None) -> str:
    """'{cue} {title} V1.1 01.00.00.00': the Cubase cycle-marker / file name convention. The version
    is the marker's own if it has one, else DS Scoring's; the timecode is the In TC (bar 1)."""
    v = version or version_of(" " + str(c.get("version") or ""))
    tc = str(c.get("in_tc") or "")
    tc = ".".join(re.split(r"[^0-9]+", tc.strip())) if re.fullmatch(r"\s*\d{1,2}([^0-9]\d{2}){3}\s*", tc) else ""
    return " ".join(x for x in (str(c.get("cue_number") or ""), str(c.get("title") or "").strip(), v, tc) if x)


def cue_marker_plan(places, existing, to_whole):
    """What to do on the cue track. existing: [{handle, title, start_time, end_time}] on that track;
    to_whole(secs) → whole notes. Returns [(op, args)] with op in create / move / same."""
    have = {}
    for m in existing:
        n = cue_number(m.get("title"))
        if n and n not in have:
            have[n] = m
    plan = []
    for num, (start, end, c) in sorted(places.items(), key=lambda kv: kv[1][0]):
        m = have.get(num)
        title = marker_title(c, version_of(m.get("title")) if m else None)
        s = max(0.0, to_whole(start))
        e = to_whole(end) if end is not None else 0.0
        if m is None:
            plan.append(("create", {"start": s, "end": e, "title": title}))
            continue
        same = (abs((m.get("start_time") or 0) - s) < EPS and abs((m.get("end_time") or 0) - e) < EPS
                and m.get("title") == title)
        plan.append(("same" if same else "move", {"handle": m["handle"], "start": s, "end": e, "title": title,
                                                  "was": m}))
    return plan


def music_start(start, end, preroll=PREROLL) -> float:
    """Where the music starts in a cue marker: 4 bars in (the marker starts at the cue's bar 1).
    A marker too short for that is taken as starting with the music."""
    start, end = float(start or 0), float(end or 0)
    return start + preroll if end - start > preroll else start


def parse_meter(text):
    """(numerator, denominator) from "3/4", "6/8"…, or None."""
    m = re.match(r"^\s*(\d{1,2})\s*/\s*(1|2|4|8|16|32)\s*$", str(text or ""))
    return (int(m.group(1)), int(m.group(2))) if m and int(m.group(1)) > 0 else None


def bars_whole(bars, meter) -> float:
    """Whole notes in that many bars of meter (n, d)."""
    n, d = meter
    return bars * n / d


def director_title(note) -> str:
    text = " ".join(str(note.get("text") or "").split())
    if len(text) > 72:
        text = text[:71].rstrip() + "…"
    by = str(note.get("by") or "").split()
    who = by[0] if by else "Director"
    return f"{note.get('cue_number')} · {who}: {text or '(picture)'}"


def at_secs(note, cue_start):
    """Where a director note goes: its time in the cue, else the cue's start."""
    secs = note.get("secs")
    return cue_start + (float(secs) if isinstance(secs, (int, float)) and secs >= 0 else 0.0)


# the link ------------------------------------------------------------------------------------------
def cue_ranges(call):
    """(ranges, only cue): the cue range markers in the open project [(start, end whole notes, cue
    number, title)], on Cue/Cues tracks if there are any, else every range marker named like a cue;
    and the cue a cue project (.kproj or its folder named after one cue) is about, or None."""
    markers = [m for m in (call("get_markers") or []) if isinstance(m, dict)]
    cue_tracks = {t.get("handle") for t in ScoringLink._tracks(call)
                  if str(t.get("name") or "").strip().lower() in CUE_TRACKS}
    out = []
    for m in markers:
        s, e = m.get("start_time") or 0, m.get("end_time") or 0
        n = cue_number(m.get("title"))
        if n and e > s and (not cue_tracks or m.get("track_handle") in cue_tracks):
            out.append((float(s), float(e), n, str(m.get("title") or "")))
    out.sort()
    try:
        file = str(ScoringLink.active(call).get("file_name") or "")
    except Exception:
        file = ""
    only = (cue_number(Path(file).stem) or cue_number(Path(file).parent.name)) if file else None
    return out, only, file


def cue_to_export(ranges, only, whole, preroll=PREROLL):
    """The cue range an Export cue tap means: a cue project's own cue, else the cue whose music is
    under the playhead (a later cue's count-in over an earlier cue's end goes to the earlier one),
    else the one the playhead is in, else the only cue marker there is."""
    if only:
        mine = [r for r in ranges if r[2] == only]
        if mine:
            return mine[0]
    if whole is not None:
        hits = [r for r in ranges if r[0] - EPS <= whole < r[1]]
        playing = [r for r in hits if music_start(r[0], r[1], preroll) - EPS <= whole]
        if playing:
            return max(playing, key=lambda r: r[0])
        if hits:
            return min(hits, key=lambda r: r[0])
    return ranges[0] if len(ranges) == 1 else None


def file_name(title) -> str:
    """A marker title as a file name: no path separators or characters macOS Finder refuses."""
    return re.sub(r"[/:\\]+", "-", str(title or "")).strip(" .") or "Cue"


class ScoringLink:
    """Talks to DS Scoring for the iPad surface.

    worker(path, params) → JSON from the Worker (DS Monitor supplies it with the secret);
    resolve(path) → the DS Scoring project ({id, title…}) a .kproj's folder belongs to, or None.
    """

    def __init__(self, worker=None, resolve=None, log=lambda m: None, store: Path | None = STORE,
                 on_change=lambda: None):
        self.worker = worker
        self.resolve = resolve
        self.log = log
        self.store = store
        self.on_change = on_change
        self.lock = threading.RLock()
        self.saved = self._load()
        self.ranges = []                # [(start whole, end whole, cue number, title)] from Eclectic
        self.ranges_key = None
        self.view = {"cue": None, "title": "", "notes": [], "loading": False, "error": None, "at": None}
        self._notes_at = {}             # cue key → time read
        self._notes = {}                # cue key → (cue, notes)
        self.last = None                # last marker run, for the iPad
        self.busy = False
        self._projects = {}             # .kproj path → (time, DS Scoring project)
        self.file = None                # the open project's .kproj, once read
        self.only_cue = None            # the cue a cue project is named after

    @property
    def ready(self) -> bool:
        return self.worker is not None and self.resolve is not None

    # settings, per Eclectic project file ---------------------------------------------------------
    def _load(self) -> dict:
        try:
            return json.loads(self.store.read_text()) if self.store else {}
        except (OSError, ValueError):
            return {}

    def _save(self):
        if not self.store:
            return
        try:
            self.store.parent.mkdir(parents=True, exist_ok=True)
            tmp = self.store.with_suffix(".tmp")
            tmp.write_text(json.dumps(self.saved, indent=1))
            tmp.replace(self.store)
        except OSError as e:
            self.log(f"[surface] couldn't save scoring settings: {e}")

    def settings(self, file: str) -> dict:
        with self.lock:
            return dict(self.saved.get(file) or {})

    def set_setting(self, file: str, **kw):
        with self.lock:
            cur = dict(self.saved.get(file) or {})
            for k, v in kw.items():
                if v is None or v == "":
                    cur.pop(k, None)
                else:
                    cur[k] = v
            self.saved[file] = cur
            self._save()

    # project ------------------------------------------------------------------------------------------
    @staticmethod
    def active(call) -> dict:
        ws = call("get_workspaces") or []
        w = next((w for w in ws if w.get("is_active")), ws[0] if ws else None)
        if not w:
            raise RuntimeError("no project open in Eclectic")
        return w

    def project(self, call):
        """(workspace, DS Scoring project, settings) for the open project."""
        if not self.ready:
            raise RuntimeError("needs DS Monitor (and DS_MONITOR_SECRET) to reach DS Scoring")
        w = self.active(call)
        file = w.get("file_name") or ""
        if not file:
            raise RuntimeError("save the Eclectic project into the project's folder first")
        self.file = file
        hit = self._projects.get(file)
        if hit and time.time() - hit[0] < 300:
            p = hit[1]
        else:
            p = self.resolve(Path(file))
            self._projects[file] = (time.time(), p)
        if not p or not p.get("id"):
            raise RuntimeError("no DS Scoring project for this folder")
        return w, p, self.settings(file)

    def sheet(self, project_id):
        out = self.worker("/monitor-cue-sheet", {"project_id": project_id})
        if not isinstance(out, dict) or not isinstance(out.get("cues"), list):
            raise RuntimeError((out or {}).get("error") or "DS Scoring didn't send the cue list")
        return out

    @staticmethod
    def _tracks(call):
        tree = call("get_track_tree") or []
        return [t for t in tree if isinstance(t, dict) and "marker" in str(t.get("type") or "").lower()]

    def _marker_track(self, call, names, create_as):
        for t in self._tracks(call):
            if str(t.get("name") or "").strip().lower() in names:
                return t["handle"], False
        return call("create_marker_track", {"name": create_as}), True

    @staticmethod
    def _episode_cues(cues, episode, only_cue=None):
        if only_cue:
            return [c for c in cues if str(c.get("cue_number") or "").lower() == only_cue]
        eps = {c.get("episode") for c in cues if c.get("episode") is not None}
        if episode is not None:
            return [c for c in cues if c.get("episode") in (episode, None)]
        if len(eps) > 1:
            raise NeedEpisode(sorted(eps))
        return cues

    def where(self, call, file, sheet, settings, existing, only=None, meter=None):
        """(start frames, how it was decided, nominal, real) for this project."""
        nominal, real = rates(sheet.get("project", {}).get("frame_rate"))
        cues = sheet["_cues"]
        if settings.get("start_tc") and settings.get("start_how") != "bar":
            f = tc_frames(settings["start_tc"], nominal)
            if f is not None:
                return f, "set", nominal, real
        if only:
            f = tc_frames(cues[0].get("in_tc"), nominal)
            if f is None:
                raise RuntimeError(f"{cues[0].get('cue_number')} has no In timecode in DS Scoring yet")
            bar = int(settings.get("cue_bar") or CUE_BAR)
            if bar > 1 and meter is None:
                meter = self.meter(call, file)[0]
            secs = float(call("musical_time_to_seconds", {"bars": bars_whole(bar - 1, meter)}) or 0) if bar > 1 else 0.0
            return int(round(f - secs * real)), "bar", nominal, real
        marks = []
        for m in existing:
            n = cue_number(m.get("title"))
            if n:
                marks.append((n, float(call("musical_time_to_seconds", {"bars": m.get("start_time") or 0}) or 0)))
        f = start_from_markers(cues, marks, nominal, real)
        if f is not None:
            return f, "markers", nominal, real
        f = start_from_cues(cues, nominal)
        if f is None:
            raise RuntimeError("no cue in DS Scoring has an In timecode yet")
        return f, "assumed", nominal, real

    # the count-in's time signature ---------------------------------------------------------------
    # Eclectic's API has no time-signature reader, but the transport reports the time signature at
    # the playhead. The count-in follows the cue's, so the one at bar 1 decides how long 4 bars are.
    def note_transport(self, file, transport):
        """Remember bar 1's time signature whenever the playhead is seen inside the first bar."""
        ts = transport.get("ts") if transport else None
        whole = transport.get("whole") if transport else None
        if not file or not ts or whole is None or not all(isinstance(x, int) and x > 0 for x in ts):
            return
        if 0 <= whole < bars_whole(1, ts) - EPS:
            cur = self.settings(file)
            if cur.get("meter_read") != f"{ts[0]}/{ts[1]}":
                self.set_setting(file, meter_read=f"{ts[0]}/{ts[1]}")

    def forget_meter(self, file):
        """A time signature changed in Eclectic: read bar 1's again next time."""
        if file and self.settings(file).get("meter_read"):
            self.set_setting(file, meter_read=None)

    def meter(self, call, file):
        """((n, d), how): set on the iPad, else read at bar 1, else read now by jumping the stopped
        playhead to the start, else 4/4 ("assumed")."""
        st = self.settings(file)
        m = parse_meter(st.get("meter"))
        if m:
            return m, "set"
        m = parse_meter(st.get("meter_read"))
        if m:
            return m, "read"
        t = call("get_transport_state") or {}
        if not t.get("is_playing") and not t.get("is_recording"):
            name = self._start_command(call)
            if name:
                call("run_command", {"name": name})
                for _ in range(20):
                    t = call("get_transport_state") or {}
                    if (t.get("musical_time") or 0) < EPS:
                        break
                    time.sleep(0.05)
                ts = (t.get("time_signature_numerator"), t.get("time_signature_denominator"))
                m = parse_meter(f"{ts[0]}/{ts[1]}")
                if m and (t.get("musical_time") or 0) < EPS:
                    self.set_setting(file, meter_read=f"{m[0]}/{m[1]}")
                    return m, "read"
        return (4, 4), "assumed"

    @staticmethod
    def _start_command(call):
        found = call("search_commands", {"query": "go to start"}) or []
        names = [f if isinstance(f, str) else (f or {}).get("name") for f in found]
        names = [n for n in names if n]
        exact = [n for n in names if n.lower() in ("go to start", "go to project start", "return to zero")]
        return (exact or names or [None])[0]

    def preroll_for(self, file) -> float:
        """The 4 bars in whole notes for this project, from what's known (no Eclectic calls)."""
        st = self.settings(file) if file else {}
        m = parse_meter(st.get("meter")) or parse_meter(st.get("meter_read")) or (4, 4)
        return bars_whole(PREROLL_BARS, m)

    # cue markers + director notes -----------------------------------------------------------------
    def bring_in(self, call) -> dict:
        """Lay down cue markers and director notes in the open project. Returns a summary."""
        w, p, settings = self.project(call)
        file = w["file_name"]
        sheet = self.sheet(p["id"])
        name = Path(file).stem
        only = cue_number(name) or cue_number(Path(file).parent.name)
        episode = settings.get("episode")
        if episode is None:
            episode = episode_of(file)
        sheet["_cues"] = self._episode_cues(sheet["cues"], episode, only)
        if not sheet["_cues"]:
            raise RuntimeError(f"DS Scoring has no cue {only}" if only else "DS Scoring has no cues for this episode")
        cue_track, made = self._marker_track(call, CUE_TRACKS, "Cues")
        existing = [m for m in (call("get_markers", {"track_handle": cue_track}) or []) if isinstance(m, dict)]
        start, how, nominal, real = self.where(call, file, sheet, settings, existing, only)
        places = cue_places(sheet["_cues"], start, nominal, real)
        cache = {}

        def to_whole(secs):
            k = round(secs, 6)
            if k not in cache:
                cache[k] = float(call("seconds_to_musical_time", {"seconds": secs}) or 0)
            return cache[k]

        plan = cue_marker_plan(places, existing, to_whole)
        create = [a for op, a in plan if op == "create"]
        if create:
            rows = call("batch_create_markers", {"track_handle": cue_track, "markers": [
                {k: v for k, v in a.items() if k != "end" or v} for a in create]}) or []
            bad = [r for r in rows if isinstance(r, dict) and r.get("error")]
            if bad:
                self.log(f"[surface] cue markers refused: {bad[:3]}")
        moved = 0
        for op, a in plan:
            if op != "move":
                continue
            was = a["was"]
            # a range's start may not pass its end: widen first, then narrow
            if a["start"] > (was.get("end_time") or 0) and (was.get("end_time") or 0) > 0:
                call("set_marker_end", {"handle": a["handle"], "end": a["end"] or 0})
                call("set_marker_start", {"handle": a["handle"], "start": a["start"]})
            else:
                call("set_marker_start", {"handle": a["handle"], "start": a["start"]})
                call("set_marker_end", {"handle": a["handle"], "end": a["end"] or 0})
            if was.get("title") != a["title"]:
                call("set_marker_title", {"handle": a["handle"], "title": a["title"]})
            moved += 1
        skipped = len(sheet["_cues"]) - len(places)
        notes = self._director(call, file, sheet, places)
        self.ranges_key = None          # read the cue ranges again
        nominal_start = frames_tc(start, nominal)
        if how != "set":
            # remember where the project starts, so later runs agree even after markers move (a cue
            # project's bar start is only shown: it's worked out again each run)
            self.set_setting(file, start_tc=nominal_start, start_how=how)
        return {"project": p.get("title") or name, "placed": len(create), "moved": moved,
                "same": sum(1 for op, _ in plan if op == "same"), "no_tc": skipped,
                "start_tc": nominal_start, "start_how": how if how != "set" else settings.get("start_how", "set"),
                "cue_bar": int(settings.get("cue_bar") or CUE_BAR) if how == "bar" else None,
                "track_made": made, **notes, "at": time.strftime("%H:%M")}

    def _director(self, call, file, sheet, places) -> dict:
        notes = [n for n in sheet.get("director_notes") or [] if str(n.get("cue_number") or "").lower() in places]
        settings = self.settings(file)
        # note id → [marker handle, the title it was given]: only markers this made, still as made,
        # are ever taken away
        mine = {k: list(v) for k, v in (settings.get("director") or {}).items()
                if isinstance(v, (list, tuple)) and len(v) == 2}
        if not notes and not mine:
            return {"notes_placed": 0, "notes_removed": 0}
        track, _ = self._marker_track(call, (DIRECTOR_TRACK.lower(),), DIRECTOR_TRACK)
        on_track = {m.get("handle"): m for m in (call("get_markers", {"track_handle": track}) or [])
                    if isinstance(m, dict)}
        titles = {m.get("title") for m in on_track.values()}
        want = {n["id"]: n for n in notes}
        removed = 0
        for nid, (handle, title) in list(mine.items()):
            m = on_track.get(handle)
            if nid in want and m is not None:
                continue
            if m is not None and m.get("title") == title:
                call("delete_marker", {"handle": handle})
                removed += 1
            mine.pop(nid, None)
        new = []
        for n in notes:
            if n["id"] in mine:
                continue
            title = director_title(n)
            if title in titles:
                continue
            start = places[str(n["cue_number"]).lower()][0]
            new.append((n["id"], {"start": float(call("seconds_to_musical_time", {"seconds": at_secs(n, start)}) or 0),
                                  "title": title, "color": DIRECTOR_COLOR}))
        if new:
            rows = call("batch_create_markers", {"track_handle": track, "markers": [m for _, m in new]}) or []
            for (nid, m), r in zip(new, rows):
                if isinstance(r, dict) and r.get("handle"):
                    mine[nid] = [r["handle"], m["title"]]
        self.set_setting(file, director=mine)
        return {"notes_placed": len(new), "notes_removed": removed}

    # the cue under the playhead -----------------------------------------------------------------------
    def read_ranges(self, call):
        """The cue range markers in the open project (cue_ranges). A cue project (named after one cue)
        shows that cue's notes wherever the playhead is: it usually sits in the bars before the cue."""
        out, only, file = cue_ranges(call)
        if file:
            self.file = file
        with self.lock:
            self.ranges = out
            self.only_cue = only

    def cue_at(self, whole):
        if whole is None:
            return None
        with self.lock:
            hits = [r for r in self.ranges if r[0] - EPS <= whole < r[1]]
        # a cue's 4 bars before the music overlap the cue before: the cue whose music is playing
        # wins, then the one that started last
        pre = self.preroll_for(self.file)
        playing = [r for r in hits if music_start(r[0], r[1], pre) - EPS <= whole]
        if playing:
            return max(playing, key=lambda r: r[0])
        return min(hits, key=lambda r: r[0]) if hits else None

    def follow(self, call, state, force=False):
        """Keep the iPad's notes on the cue under the playhead. Called whenever Eclectic's state
        changes; reads markers and notes on this thread, so call it off the event thread."""
        if not self.ready or not state or not state.get("connected"):
            return False
        if state.get("meter_rev") != getattr(self, "_meter_rev", None):
            if getattr(self, "_meter_rev", None) is not None:
                self.forget_meter(self.file)
            self._meter_rev = state.get("meter_rev")
        key = (state.get("project_rev"), state.get("markers_rev"))
        if key != self.ranges_key or force:
            self.ranges_key = key
            try:
                self.read_ranges(call)
            except Exception as e:
                self.log(f"[surface] reading cue markers: {e}")
        self.note_transport(self.file, state.get("transport") or {})
        r = self.cue_at((state.get("transport") or {}).get("whole"))
        if self.only_cue and (not r or r[2] != self.only_cue):
            r = next((x for x in self.ranges if x[2] == self.only_cue), None) or (0, 0, self.only_cue, self.only_cue)
        cue = r[2] if r else None
        changed = cue != self.view["cue"]
        if changed:
            with self.lock:
                self.view = {"cue": cue, "title": r[3] if r else "", "notes": [], "loading": bool(cue),
                             "error": None, "at": None}
            if cue in self._notes:
                with self.lock:
                    self.view.update(notes=self._notes[cue][1], loading=False, at=self._notes[cue][2])
            self.on_change()
        if cue and (force or changed or time.time() - self._notes_at.get(cue, 0) > NOTES_TTL):
            self._notes_at[cue] = time.time()
            self._read_notes(call, cue)
        return changed

    def _read_notes(self, call, cue):
        try:
            w, p, settings = self.project(call)
            params = {"project_id": p["id"], "cue_number": cue}
            ep = settings.get("episode")
            if ep is None:
                ep = episode_of(w.get("file_name"))
            if ep is not None:
                params["episode"] = ep
            out = self.worker("/monitor-cue-notes", params) or {}
            if out.get("error"):
                raise RuntimeError(out["error"])
            notes = out.get("notes") or []
            err = None if out.get("cue") else (
                "Several episodes have this cue: pick the episode" if out.get("reason") == "ambiguous"
                else "DS Scoring has no such cue")
        except Exception as e:
            notes, err = [], str(e)
        at = time.strftime("%H:%M")
        self._notes[cue] = (cue, notes, at)
        with self.lock:
            if self.view["cue"] == cue:
                self.view.update(notes=notes, loading=False, error=err, at=at)
        self.on_change()

    def snapshot(self) -> dict:
        with self.lock:
            return {"cue": dict(self.view), "last": self.last, "busy": self.busy, "ready": self.ready,
                    "settings": {k: v for k, v in self.settings(self.file).items() if k != "director"}
                    if self.file else {}}


class NeedEpisode(RuntimeError):
    def __init__(self, episodes):
        super().__init__("this project has several episodes: pick one")
        self.episodes = episodes
