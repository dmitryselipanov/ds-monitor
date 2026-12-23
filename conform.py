"""Conform to New Cut: move a film's cues to a new picture cut without exporting again.

Opened from DS Monitor's menu, or:  python3 conform.py [--project "Name"]

Runs a page on this Mac only (127.0.0.1, with a one-time key in its address) that goes through
five steps, each of which has to pass before the next opens:

    1  Files      old cuts, new cut, cue list, stems folder
    2  Timecode   type the burnt-in timecode under three frames of every film, and the timecode
                  the finished film starts at
    3  Match      each cue is found in the new cut by picture and by sound, separately
    4  Approve    old and new first and last frames side by side, one cue at a time
    5  Copies     re-stamped copies in a new folder, each one reopened and checked, plus a report

The originals are only ever read. DS Scoring gets the new times from a separate button that
opens for cues whose copies passed. The matching is in conform_match.py, the files in
conform_files.py; README.md has the rules.
"""

from __future__ import annotations

import argparse
import atexit
import csv
import json
import os
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import conform_files as cf
from bwf_check import RATES, normalize_rate
from video_publisher import local_dropbox_project

HERE = Path(__file__).resolve().parent
WORKER = "https://ds-note-worker.drumadima.workers.dev"
READINGS = (0.06, 0.5, 0.94)             # where in each film a timecode is read
IDLE_EXIT = 3600                         # seconds without the page before the program ends
PRO_TOOLS_NOTE = ("These files haven't been opened in Pro Tools. The checks here are against the "
                  "Broadcast Wave format and Cubase's own exports.")


class Problem(Exception):
    """Something to tell the person; nothing was written."""


def find_ffmpeg() -> str | None:
    found = shutil.which("ffmpeg")
    places = ["/opt/homebrew/bin/ffmpeg", "/usr/local/bin/ffmpeg",
              "/Applications/Shutter Encoder.app/Contents/Resources/Library/ffmpeg"]
    return found or next((p for p in places if os.access(p, os.X_OK)), None)


# ── The job ────────────────────────────────────────────────────────────────

@dataclass
class Cut:
    """One film file with its sound: an old act, or the new cut."""
    video: Path
    wav: Path
    film: object = None                  # conform_match.Film
    picture: object = None
    readings: dict[int, str] = field(default_factory=dict)     # frame index → typed timecode
    burnt: int | None = None             # where the burnt-in numbers start
    final: str = ""                      # new cut only: where the finished film starts, typed
    start: int | None = None             # what the cues are counted from
    problem: str = ""

    def places(self) -> list[int]:
        return [int(self.film.count * p) for p in READINGS]


@dataclass
class Cue:
    number: str
    title: str
    tc_in: str
    tc_out: str
    id: str = ""                         # DS Scoring ids, when the list came from there
    version: str = ""
    old_in: int | None = None
    old_out: int | None = None
    cut: Cut | None = None
    files: cf.CueFiles | None = None
    match: object = None                 # conform_match.Result
    held: list[str] = field(default_factory=list)      # reasons from outside the match
    approved: str = ""                   # "" or how it was approved
    rows: list[dict] = field(default_factory=list)
    written: bool = False
    failed: str = ""
    scoring: str = ""


class Job:
    def __init__(self, project: str = "", ffmpeg: str | None = None):
        self.lock = threading.RLock()
        self.project, self.project_id = project, ""
        self.rate = "23.976"
        self.ffmpeg = ffmpeg
        self.old: list[Cut] = []
        self.new: Cut | None = None
        self.cues: list[Cue] = []
        self.stems_root: Path | None = None
        self.skipped_folders: list[str] = []
        self.out: Path | None = None
        self.step = 1
        self.busy = ""
        self.error = ""
        self.tmp = Path(tempfile.mkdtemp(prefix="ds-conform-"))
        atexit.register(shutil.rmtree, self.tmp, True)

    # Step 1 ─────────────────────────────────────────────────────────────────

    def setup(self, old: list[tuple[str, str]], new: tuple[str, str], cues: list[dict], stems: str,
              rate: str = "23.976") -> None:
        """Read the films. Everything decided earlier is dropped."""
        rate = normalize_rate(rate) or ""
        if rate not in RATES:
            raise Problem("that frame rate isn't supported")
        if not old or not cues:
            raise Problem("add at least one old cut and a cue list")
        cuts = [Cut(Path(v), Path(w)) for v, w in [*old, new]]
        for c in cuts:
            for p in (c.video, c.wav):
                if not p.is_file():
                    raise Problem(f"not found: {p}")
        videos = [c.video.resolve() for c in cuts]
        if len(set(videos)) != len(videos):
            raise Problem("the same video is listed twice")
        root = Path(stems)
        if not root.is_dir():
            raise Problem(f"not found: {root}")
        self.rate, self.stems_root = rate, root
        self.cues, self.old, self.new, self.step, self.out = [], [], None, 1, None
        self.cues = [self._cue(c) for c in cues]
        numbers = [c.number.casefold() for c in self.cues]
        for c in self.cues:
            if numbers.count(c.number.casefold()) > 1:
                c.held.append("this cue number is in the list more than once")
        import conform_match as cm
        for i, c in enumerate(cuts):
            c.film = cm.read_film(self.ffmpeg, c.video, rate, self.tmp / f"{secrets.token_hex(4)}.raw",
                                  lambda n, total, c=c: self._say(f"Reading {c.video.name}: {100 * n // total}%"))
            self._say(f"Reading the sound of {c.video.name}")
            c.film.sound = cm.read_sound(self.ffmpeg, c.wav)
            if c.film.sound is None:
                raise Problem(f"no sound in {c.wav.name}")
            seconds = c.film.count / float(RATES[rate][1])
            if abs(len(c.film.sound) / cm.SR - seconds) > max(2.0, seconds * 0.002):
                raise Problem(f"{c.wav.name} isn't as long as {c.video.name}; is it the right sound?")
            own = cm.read_sound(self.ffmpeg, c.video, c.film.first)
            c.film.lag, c.film.lag_known = cm.sound_lag(c.film.sound, own, rate)
            c.picture = cm.Picture.of(c.film.thumbs)
        self.old, self.new = cuts[:-1], cuts[-1]
        self.step = 2

    def _cue(self, row: dict) -> Cue:
        c = Cue(str(row.get("number", "")).strip(), str(row.get("title", "")).strip(),
                str(row.get("in", "")).strip(), str(row.get("out", "")).strip(),
                str(row.get("id") or ""), str(row.get("version") or ""))
        if not c.number:
            raise Problem("a row in the cue list has no cue number")
        try:
            c.old_in = cf.parse_tc(c.tc_in, self.rate)
            c.old_out = cf.parse_tc(c.tc_out, self.rate)
            if c.old_out - c.old_in < RATES[self.rate][0]:
                c.held.append("the out time in the cue list isn't after the in time")
        except ValueError as e:
            c.held.append(f"the cue list has a time that can't be used ({e})")
        return c

    # Step 2 ─────────────────────────────────────────────────────────────────

    def cut(self, i: int) -> Cut:
        return [*self.old, self.new][i]

    def read_timecode(self, i: int, index: int, text: str) -> None:
        """A burnt-in timecode the person typed. The film's start is known once all three agree."""
        if self.step < 2:
            raise Problem("read the films first")
        cut = self.cut(i)
        if index not in cut.places():
            raise Problem("unknown frame")
        cut.burnt, cut.start, cut.problem = None, None, ""
        self._forget_matches()
        if text.strip():
            cut.readings[index] = text.strip()
        else:
            cut.readings.pop(index, None)
        starts = {}
        try:
            for n, tc in cut.readings.items():
                starts[n] = cf.parse_tc(tc, self.rate) - n
        except ValueError as e:
            cut.problem = str(e)
            return
        if len(starts) < len(READINGS):
            return
        if len(set(starts.values())) > 1:
            cut.problem = "the three timecodes don't belong to one start: check the typing"
            return
        start = next(iter(starts.values()))
        embedded = cut.film.embedded_tc
        if start < 0:
            cut.problem = "that would start before 00:00:00:00"
        elif embedded and cf.parse_tc(embedded.replace(";", ":"), self.rate) != start:
            cut.problem = (f"the file itself says it starts at {embedded}, "
                           f"the burnt-in numbers say {cf.format_tc(start, self.rate)}")
        else:
            cut.burnt = start
            if cut is self.new:
                self._count_from_final()
            else:
                cut.start = start
        spans = sorted((c.start, c.start + c.film.count, c.video.name) for c in self.old if c.start is not None)
        for a, b in zip(spans, spans[1:]):
            if b[0] < a[1]:
                cut.start = None
                cut.problem = f"{a[2]} and {b[2]} would overlap"

    def final_start(self, text: str) -> None:
        """Where the finished film starts. Always asked: an export's burnt-in numbers can start at
        another hour than the film that finishing and the dub stage work to."""
        if self.step < 2:
            raise Problem("read the films first")
        self._forget_matches()
        self.new.final, self.new.problem = text.strip(), ""
        self._count_from_final()

    def _count_from_final(self) -> None:
        cut = self.new
        cut.start = None
        if cut.burnt is None or not cut.final:
            return
        try:
            final = cf.parse_tc(cut.final, self.rate)
        except ValueError as e:
            cut.problem = str(e)
            return
        if (final - cut.burnt) % cf.parse_tc("01:00:00:00", self.rate):
            cut.problem = (f"the burnt-in numbers start at {cf.format_tc(cut.burnt, self.rate)}, which isn't a whole "
                           f"number of hours from {cut.final}")
            return
        cut.start = final

    def _forget_matches(self) -> None:
        self.step = min(self.step, 2)
        for c in self.cues:
            c.match, c.cut, c.files, c.approved = None, None, None, ""

    # Step 3 ─────────────────────────────────────────────────────────────────

    def match(self) -> None:
        import conform_match as cm
        if self.step < 2 or any(c.start is None for c in [*self.old, self.new]):
            raise Problem("every film needs its three timecodes, and the new cut the start of the finished film")
        self._forget_matches()
        folders = [p for p in sorted(self.stems_root.iterdir()) if p.is_dir() and not p.name.startswith(".")]
        used = set()
        index = cm.SoundIndex(self.new.film.sound)
        for i, cue in enumerate(self.cues, 1):
            self._say(f"Matching {cue.number} ({i} of {len(self.cues)})")
            mine = [p for p in folders if (m := cf.CUE_PREFIX.match(p.name + " "))
                    and m.group(1).casefold() == cue.number.casefold()]
            used.update(mine)
            if cue.held:
                continue
            end = cue.old_out
            if len(mine) == 1:
                cue.files = cf.scan_cue(mine[0], cue.number, cue.old_in, self.rate)
                samples = max((f.wav.frames for f in cue.files.stems), default=0)
                # Music can last longer than the out time: the whole file has to fit the picture.
                end = max(end, cue.old_in + -(-samples // cf.frames_to_samples(1, self.rate)))
            elif mine:
                cue.files = cf.CueFiles(mine[0], problems=["more than one stems folder for this cue: " +
                                                           ", ".join(p.name for p in mine)])
            cue.cut = next((c for c in self.old if c.start <= cue.old_in < c.start + c.film.count), None)
            if cue.cut is None:
                cue.held.append("no old cut covers this cue's timecode")
                continue
            a = cue.old_in - cue.cut.start
            cue.match = cm.match_cue(cue.cut.film, cue.cut.picture, self.new.film, self.new.picture, index,
                                     a, end - cue.cut.start, self.rate)
        for cut in self.old:
            if not (cut.film.lag_known and self.new.film.lag_known):
                cm.judge_reel([c.match for c in self.cues if c.cut is cut and c.match])
        self._check_order()
        self.skipped_folders = [p.name for p in folders if p not in used]
        self.step = 4

    def _check_order(self) -> None:
        """Cues that swap places in the new film are held: a scene moved, or a match is wrong."""
        good = sorted((c for c in self.cues if c.match and not c.match.hard and c.match.offset is not None),
                      key=lambda c: c.old_in)
        for a, b in zip(good, good[1:]):
            if self.new_in(a) >= self.new_in(b):
                for c, other in ((a, b), (b, a)):
                    text = f"out of order with {other.number} in the new cut"
                    if text not in c.match.hard:
                        c.match.hard.append(text)

    def new_in(self, cue: Cue) -> int:
        return self.new.start + cue.old_in - cue.cut.start + cue.match.offset

    def reasons(self, cue: Cue) -> list[str]:
        out = list(cue.held)
        if cue.match:
            out += cue.match.reasons
        if cue.files is None and not cue.held:
            out.append("no stems folder for this cue")
        elif cue.files:
            out += cue.files.problems
        return out

    def releasable(self, cue: Cue) -> bool:
        """Held only for something a person may decide, with a certain start and complete files."""
        return bool(cue.match and cue.match.releasable and not cue.held and cue.files and not cue.files.problems)

    # Step 4 ─────────────────────────────────────────────────────────────────

    def approve(self, number: str, stems: int, typed: str = "") -> None:
        cue = self.cue(number)
        if self.step < 4 or cue.written:
            raise Problem("this cue can't be approved now")
        ready = not self.reasons(cue)
        if not ready and not self.releasable(cue):
            raise Problem("this cue is held")
        proposed = cf.format_tc(self.new_in(cue), self.rate)
        if not ready and typed.strip() != proposed:
            raise Problem(f"to approve a held cue, type its new timecode exactly: {proposed}")
        found = len(cue.files.stems)
        if stems != found:
            raise Problem(f"the folder has {found} WAV files, not {stems}. "
                          "Check for a missing or extra stem")
        now = cf.scan_cue(cue.files.folder, cue.number, cue.old_in, self.rate)
        if now.problems or [(f.path, f.size) for f in now.files] != [(f.path, f.size) for f in cue.files.files]:
            raise Problem("the files in the folder changed; run the match again")
        cf.freeze(now)
        cue.files = now
        cue.approved = "passed both checks" if ready else \
            "approved by hand although: " + "; ".join(cue.match.reasons)

    def withdraw(self, number: str) -> None:
        cue = self.cue(number)
        if not cue.written:
            cue.approved = ""

    def cue(self, number: str) -> Cue:
        for c in self.cues:
            if c.number == number:
                return c
        raise Problem("unknown cue")

    # Step 5 ─────────────────────────────────────────────────────────────────

    def write(self, parent: str) -> Path:
        todo = [c for c in self.cues if c.approved and not c.written]
        if self.step < 4 or not todo:
            raise Problem("approve at least one cue first")
        place = Path(parent)
        if not place.is_dir():
            raise Problem(f"not found: {place}")
        stamp = datetime.now().strftime("%Y-%m-%d %H.%M.%S")
        out = place / f"{self.project or 'Cues'} - new cut {stamp}".replace("/", "-")
        cf.check_output_root(out, [self.stems_root, *(c.files.folder for c in todo)])
        out.mkdir()
        self.out = out
        for c in todo:
            c.failed = ""
            try:
                c.rows = cf.write_cue(c.files, c.old_in, self.new_in(c), self.rate, out, self.ffmpeg, self._say)
                c.written = True
            except (cf.Refused, OSError, ValueError) as e:
                c.failed, c.approved = str(e), ""
        write_report(self, out, todo)
        self.step = 5
        return out

    # After ──────────────────────────────────────────────────────────────────

    def update_scoring(self, send=None) -> None:
        """Give DS Scoring the new times, for cues whose copies passed and only over the old times."""
        send = send or worker
        for c in self.cues:
            if not c.written or c.scoring == "updated":
                continue
            if not c.id or not c.version:
                c.scoring = "not updated: the cue list didn't come from DS Scoring"
                continue
            move = self.new_in(c) - c.old_in
            try:
                answer = send("/monitor-conform", {
                    "project_id": self.project_id, "cue_id": c.id, "version_id": c.version,
                    "old_in": c.tc_in, "old_out": c.tc_out,
                    "new_in": cf.format_tc(c.old_in + move, self.rate),
                    "new_out": cf.format_tc(c.old_out + move, self.rate)})
                c.scoring = "updated" if answer.get("updated") else \
                    "not updated: " + str(answer.get("reason") or answer.get("error") or "no answer")
            except (OSError, ValueError) as e:
                c.scoring = f"not updated: {e}"

    def _say(self, text: str) -> None:
        self.busy = text

    def state(self) -> dict:
        def cut(i, c):
            return {"i": i, "video": c.video.name, "new": c is self.new, "problem": c.problem,
                    "start": None if c.start is None else cf.format_tc(c.start, self.rate),
                    "burnt": None if c.burnt is None else cf.format_tc(c.burnt, self.rate), "final": c.final,
                    "places": [{"index": n, "tc": c.readings.get(n, "")} for n in c.places()]}

        def cue(c):
            d = {"number": c.number, "title": c.title, "old": c.tc_in, "held": self.reasons(c) if self.step >= 4 else [],
                 "approved": c.approved, "written": c.written, "failed": c.failed, "scoring": c.scoring,
                 "releasable": self.releasable(c), "files": len(c.files.stems) if c.files else 0,
                 "names": [f.path.name for f in c.files.files] if c.files else []}
            if c.match and c.match.offset is not None and not c.match.hard:
                m, a = c.match, c.old_in - c.cut.start
                b = a + m.frames - 1
                d.update(new=cf.format_tc(self.new_in(c), self.rate), kind=m.kind,
                         sound=None if m.sound_vs_picture is None else m.sound.windows,
                         frames=[[self.old.index(c.cut), a], [len(self.old), a + m.offset],
                                 [self.old.index(c.cut), b], [len(self.old), b + m.offset]])
            return d
        cuts = [*self.old, self.new] if self.new else []
        return {"step": self.step, "busy": self.busy, "error": self.error, "project": self.project,
                "cuts": [cut(i, c) for i, c in enumerate(cuts)], "cues": [cue(c) for c in self.cues],
                "out": str(self.out or ""), "note": PRO_TOOLS_NOTE}


# ── Report ─────────────────────────────────────────────────────────────────

def write_report(job: Job, out: Path, todo: list[Cue]) -> None:
    """Report.txt to read, Files.csv with every file. Written once, into the new folder."""
    ok = [c for c in todo if c.written]
    lines = [f"{job.project or 'Cues'}: moved to the new cut", datetime.now().strftime("%d %B %Y, %H:%M"), "",
             PRO_TOOLS_NOTE, "The originals were not changed.", "",
             f"{len(ok)} cues copied, {sum(len(c.rows) for c in ok)} files, every one reopened and checked.", ""]
    lines += ["FILMS (start confirmed from three burnt-in timecodes each)"]
    for c in [*job.old, job.new]:
        lines.append(f"  {cf.format_tc(c.start, job.rate)}  {c.video}{'   NEW CUT' if c is job.new else ''}")
        lines.append("               " + ", ".join(f"frame {n} reads {t}" for n, t in sorted(c.readings.items())))
        if c.burnt != c.start:
            lines.append(f"               The burnt-in numbers start at {cf.format_tc(c.burnt, job.rate)}. The start "
                         f"typed for the finished film is {cf.format_tc(c.start, job.rate)}, and the copies use that.")
    lines += ["", "COPIED"] + ([] if ok else ["  none"])
    for c in ok:
        m = c.match
        lines.append(f"  {c.number} {c.title}: {cf.format_tc(c.old_in, job.rate)} to "
                     f"{cf.format_tc(job.new_in(c), job.rate)}, {len(c.rows)} files, {c.approved}")
        lines.append(f"      {m.matched} of {m.frames} frames compared and matched; " +
                     ("no sound comparison" if m.sound_vs_picture is None else
                      f"sound agrees in {m.sound.windows} places"))
    lines += ["", "NOT COPIED"]
    rest = [c for c in job.cues if c not in ok]
    for c in rest:
        why = [c.failed] if c.failed else job.reasons(c) or \
            ["copied earlier" if c.written else "passed, but not approved"]
        lines.append(f"  {c.number} {c.title}")
        lines += [f"      {w}" for w in why]
    lines += [f"  Folder without a cue in the list: {name}" for name in job.skipped_folders]
    if not rest and not job.skipped_folders:
        lines.append("  nothing")
    with open(out / "Report.txt", "x", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")
    columns = ["cue", "original", "copy", "result", "why", "old", "new", "changed", "original_sha256", "copy_sha256"]
    with open(out / "Files.csv", "x", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, columns)
        w.writeheader()
        for c in ok:
            w.writerows(c.rows)
        for c in rest:
            for item in c.files.files if c.files else []:
                w.writerow({"cue": c.files.folder.name, "original": str(item.path), "result": "NOT COPIED",
                            "why": c.failed or "; ".join(job.reasons(c)) or "not approved", "old": c.tc_in})
            for text in c.files.problems if c.files else []:
                w.writerow({"cue": c.files.folder.name, "original": "", "result": "PROBLEM", "why": text, "old": c.tc_in})


# ── DS Scoring ─────────────────────────────────────────────────────────────

def worker(path: str, body: dict | None = None) -> dict:
    """The DS Scoring Worker, with DS Monitor's own key. Errors come back as ValueError text."""
    secret = os.environ.get("DS_MONITOR_SECRET", "").strip()
    if not secret:
        raise ValueError("DS_MONITOR_SECRET isn't set; start this from DS Monitor's menu")
    req = urllib.request.Request(WORKER + path, None if body is None else json.dumps(body).encode(), {
        "Authorization": f"Bearer {secret}", "Content-Type": "application/json", "User-Agent": "ds-monitor"})
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read())
    except urllib.error.HTTPError as e:
        try:
            text = json.loads(e.read()).get("error")
        except ValueError:
            text = None
        raise ValueError(text or f"DS Scoring answered {e.code}") from None


def scoring_cues(project: str) -> dict:
    """{project_id, frame_rate, stems, cues} from DS Scoring for the setup page."""
    data = worker("/monitor-conform?project=" + urllib.parse.quote(project))
    stems = ""
    try:
        root = local_dropbox_project(data.get("dropbox_base_path") or "") / "Mix" / "Prep"
        stems = str(root) if root.is_dir() else ""
    except (ValueError, OSError):
        pass
    return {"project_id": data["project_id"], "frame_rate": data.get("frame_rate"), "stems": stems,
            "cues": [{"number": c["cue_number"], "title": c.get("title") or "", "in": c.get("in") or "",
                      "out": c.get("out") or "", "id": c["id"], "version": c.get("version_id") or ""}
                     for c in data["cues"]]}


def csv_cues(path: str) -> list[dict]:
    """A cue list from a CSV with the columns Cue, Title, In and Out."""
    with open(path, encoding="utf-8-sig", newline="") as f:
        rows = [{(k or "").strip().casefold(): (v or "").strip() for k, v in r.items() if isinstance(v, str)}
                for r in csv.DictReader(f)]
    if not rows or not {"cue", "in", "out"} <= set(rows[0]):
        raise Problem("the CSV needs the columns Cue, Title, In and Out")
    return [{"number": r["cue"], "title": r.get("title", ""), "in": r["in"], "out": r["out"]}
            for r in rows if r["cue"]]


def choose(kind: str, prompt: str) -> str:
    """A normal macOS file or folder dialog. "" if cancelled."""
    what = "choose folder" if kind == "folder" else "choose file"
    script = ("on run argv\nactivate\nreturn POSIX path of (" + what + " with prompt (item 1 of argv))\nend run")
    run = subprocess.run(["/usr/bin/osascript", "-e", script, prompt], capture_output=True, text=True)
    return run.stdout.strip()


# ── The page ───────────────────────────────────────────────────────────────

class Server:
    def __init__(self, job: Job, port: int = 0):
        self.job, self.key, self.seen = job, secrets.token_urlsafe(24), time.time()
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def answer(self, code, body, kind="application/json"):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(data)))
                self.send_header("Cache-Control", "no-store")
                self.send_header("Referrer-Policy", "no-referrer")
                self.send_header("Content-Security-Policy", "default-src 'self'; style-src 'unsafe-inline'; "
                                 "script-src 'unsafe-inline'; frame-ancestors 'none'")
                self.end_headers()
                self.wfile.write(data)

            def allowed(self, query):
                host = self.headers.get("Host", "")
                origin = self.headers.get("Origin")
                here = f"127.0.0.1:{outer.port}"
                return (host == here and origin in (None, f"http://{here}")
                        and secrets.compare_digest(query.get("key", ""), outer.key))

            def handle_any(self, body=None):
                url = urllib.parse.urlsplit(self.path)
                query = dict(urllib.parse.parse_qsl(url.query))
                if not self.allowed(query):
                    return self.answer(403, {"error": "not allowed"})
                outer.seen = time.time()
                try:
                    out = outer.get(url.path, query) if body is None else outer.post(url.path, body)
                except (Problem, cf.Refused, ValueError, KeyError, TypeError, OSError) as e:
                    return self.answer(400, {"error": str(e) or type(e).__name__})
                if isinstance(out, tuple):
                    return self.answer(200, *out)
                return self.answer(200, out if out is not None else {})

            def do_GET(self):
                self.handle_any()

            def do_POST(self):
                size = int(self.headers.get("Content-Length") or 0)
                if size > 4_000_000:
                    return self.answer(413, {"error": "too large"})
                try:
                    body = json.loads(self.rfile.read(size) or b"{}")
                except ValueError:
                    return self.answer(400, {"error": "bad request"})
                self.handle_any(body)

            def log_message(self, *args):
                pass

        self.http = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self.http.daemon_threads = True
        self.port = self.http.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/?key={self.key}"

    def get(self, path, query):
        if path == "/":
            return (HERE / "conform_page.html").read_bytes(), "text/html; charset=utf-8"
        if path == "/state":
            return self.job.state()
        if path == "/frame":
            import conform_match as cm
            try:
                return cm.grab_frame(self.job.ffmpeg, self.job.cut(int(query["film"])).film,
                                     int(query["index"]), self.job.rate), "image/jpeg"
            except cm.MatchError as e:
                raise Problem(str(e)) from None
        raise Problem("unknown address")

    def post(self, path, b):
        job = self.job
        if path == "/choose":
            return {"path": choose(b["kind"], str(b.get("prompt") or "Choose"))}
        if path == "/scoring-cues":
            found = scoring_cues(b["project"])
            return found
        if path == "/csv-cues":
            return {"cues": csv_cues(b["path"])}
        with job.lock:
            if job.busy:
                raise Problem("still working")
            job.error = ""
            if path == "/setup":
                job.project, job.project_id = str(b.get("project") or ""), str(b.get("project_id") or "")
                self.run("Checking the files", job.setup, [tuple(x) for x in b["old"]], tuple(b["new"]), b["cues"],
                         b["stems"], str(b.get("rate") or "23.976"))
            elif path == "/timecode":
                job.read_timecode(int(b["film"]), int(b["index"]), str(b["tc"]))
            elif path == "/final-start":
                job.final_start(str(b["tc"]))
            elif path == "/match":
                self.run("Matching", job.match)
            elif path == "/approve":
                job.approve(b["cue"], int(b["stems"]), str(b.get("typed") or ""))
            elif path == "/withdraw":
                job.withdraw(b["cue"])
            elif path == "/write":
                self.run("Copying", job.write, b["folder"])
            elif path == "/scoring":
                self.run("Updating DS Scoring", job.update_scoring)
            else:
                raise Problem("unknown address")
        return job.state()

    def run(self, label, fn, *args):
        """One long task at a time, in the background; the page follows `busy`."""
        self.job.busy = label

        def work():
            try:
                fn(*args)
            except Exception as e:             # shown on the page; nothing was marked as done
                self.job.error = str(e) or type(e).__name__
                if not isinstance(e, (Problem, cf.Refused, OSError, ValueError)) and type(e).__name__ != "MatchError":
                    import traceback
                    traceback.print_exc()
            finally:
                self.job.busy = ""
        threading.Thread(target=work, daemon=True).start()

    def serve(self):
        def watch():
            while time.time() - self.seen < IDLE_EXIT or self.job.busy:
                time.sleep(30)
            self.http.shutdown()
        threading.Thread(target=watch, daemon=True).start()
        self.http.serve_forever()


def missing() -> str | None:
    """What this Mac still needs, or None."""
    try:
        import numpy  # noqa: F401
    except ImportError:
        return f"Conform to New Cut needs numpy. In Terminal: {sys.executable} -m pip install numpy"
    if not find_ffmpeg():
        return "Conform to New Cut needs ffmpeg. In Terminal: brew install ffmpeg"
    return None


def main() -> int:
    parser = argparse.ArgumentParser(description="Move cues to a new picture cut")
    parser.add_argument("--project", default="")
    parser.add_argument("--no-browser", action="store_true")
    args = parser.parse_args()
    lacking = missing()
    if lacking:
        print(lacking)
        return 1
    server = Server(Job(args.project, find_ffmpeg()))
    if args.no_browser:
        print(server.url, flush=True)
    else:
        subprocess.run(["/usr/bin/open", server.url])
    try:
        server.serve()
    except KeyboardInterrupt:
        pass
    return 0


if __name__ == "__main__":
    sys.exit(main())
