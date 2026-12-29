"""Finder colours on cue folders: each cue's Cubase folder carries its DS Scoring stage as a tag.

Every few seconds StageFeed asks the Worker (/monitor-stages) whether any cue changed, and fetches
every running project's cues when one did. monitor.py's thread then finds their folders in PROJECTS ({Project}/…/{cue} {title}, episodes in EP01 or R1 folders)
and sets a Finder tag named after the stage, in the colour DS Scoring shows (DEFAULT_STATUSES in
ds-scoring's src/app.jsx uses the same ones). The stage always comes from
DS Scoring: nothing here changes a stage, and the director's status is never shown.

Only stage tags are ever added or taken off; any other tag on the folder stays. A cue in Spotting
and an omitted one have no stage tag. A folder is read again every RECHECK_SECONDS, so a stage tag
removed by hand comes back. If DS Scoring can't be reached, the folders keep their colours.

DropboxColors does the same for the cue folders in the projects' Dropbox folders, where a colour
means the files are there: see KINDS. It also reports a finished stem export in Mix/Prep to the
Worker (/monitor-mix-prep), which moves the cue to Mixing once Dropbox has all the files, and says
so on this Mac (on_export), at any stage: export_notice.py.

The folders that hold the cue folders get one fixed colour, their stage's: LOCAL_ROOTS and
DROPBOX_ROOTS.

Off switches in ~/.ds-monitor-config.json: "cue_folder_colors": false (everything),
"dropbox_folder_colors": false (Dropbox only)
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import subprocess
import threading
import time
import unicodedata
import urllib.request
from pathlib import Path

from video_publisher import local_dropbox_project

STAGES_URL = "https://ds-note-worker.drumadima.workers.dev/monitor-stages"
MIX_PREP_URL = "https://ds-note-worker.drumadima.workers.dev/monitor-mix-prep"
CONFIG_PATH = Path.home() / ".ds-monitor-config.json"
CHECK_SECONDS = 10
FULL_SECONDS = 60  # with no change reported, the full list and the PROJECTS folders are still checked this often
RECHECK_SECONDS = 30 * 60
MAX_DEPTH = 4  # {Project}/{Film Score}/{EP01}/{cue}

# DS Scoring stage → (tag name, Finder's colour number)
TAGS = {
    "st_writ": ("Writing", 1),       # gray
    "st_comp": ("Composed", 4),      # blue
    "st_orch": ("Orchestrated", 6),  # red
    "st_rec": ("Recorded", 3),       # purple
    "st_mix": ("Mixing", 7),         # orange
    "st_del": ("Delivered", 2),      # green
}
UNTAGGED = "st_spot"  # Spotting has no colour, like an omitted cue
OURS = {name for name, _ in TAGS.values()} | {"Spotting"}
# Finder's own colour tags, as DS Blueprint or a right-click sets them
PLAIN_TAGS = ("Gray\n1", "Grey\n1", "Green\n2", "Purple\n3", "Blue\n4", "Yellow\n5", "Red\n6", "Orange\n7")
# Main folders → the stage whose colour they always have, whatever is in them.
LOCAL_ROOTS = {"film score": "st_comp", "scoring": "st_comp"}  # directly in the project's folder
DROPBOX_ROOTS = (
    ("Scoring", "st_comp"),
    ("Orchestration", "st_orch"),
    ("Orchestration/Prep", "st_orch"),
    ("Orchestration/Deliveries", "st_orch"),
    ("Orchestration/Copyist", "st_orch"),
    ("Rec Prep", "st_rec"),
    ("Mix", "st_mix"),
    ("Mix/Prep", "st_mix"),
    ("Mix/Deliveries", "st_mix"),
    ("Delivery", "st_del"),
)
TAG_KEY = "com.apple.metadata:_kMDItemUserTags"
INFO_KEY = "com.apple.FinderInfo"  # 32 bytes; byte 9 holds the label colour in bits 1-3

CUE_FOLDER = re.compile(r"^(\d{1,3}m(?:\d{1,3}[a-z]?|[a-z]))(?=$|[\s_.-])", re.IGNORECASE)
EPISODE_FOLDER = re.compile(r"^(?:EP|R)\s*0*(\d{1,3})$", re.IGNORECASE)
SKIP_DIRS = {"audio", "edits", "images", "mixdown", "video exports", "auto saves", "freeze",
             "track pictures", "fades", "presets", "stems", "bounces", "video", "renders",
             "guides", "pre-production", "_takes_staging"}


# ── Finder tags ────────────────────────────────────────────────────────────────

def _xattr(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["/usr/bin/xattr", *args], capture_output=True, text=True, timeout=10)


def read_tags(folder: Path) -> list[str]:
    """The folder's tags as macOS stores them, "Name\\nColour number". Raises if they can't be read,
    so a failed read is never taken for "no tags" and written over."""
    r = _xattr("-px", TAG_KEY, str(folder))
    if r.returncode != 0:
        if "No such xattr" in r.stderr:
            return []
        raise OSError(r.stderr.strip() or "xattr failed")
    tags = plistlib.loads(bytes.fromhex("".join(r.stdout.split())))
    return [str(t) for t in tags]


def write_tags(folder: Path, tags: list[str]) -> None:
    if tags:
        r = _xattr("-wx", TAG_KEY, plistlib.dumps(tags, fmt=plistlib.FMT_BINARY).hex(), str(folder))
    else:
        r = _xattr("-d", TAG_KEY, str(folder))
    if r.returncode != 0:
        raise OSError(r.stderr.strip() or "xattr failed")


def with_stage(tags: list[str], stage: str | None) -> list[str]:
    """The tags with the stage's one in place of any other stage tag."""
    kept = [t for t in tags if t.split("\n")[0] not in OURS]
    if stage in TAGS:
        name, colour = TAGS[stage]
        kept.append(f"{name}\n{colour}")
    return kept


def label_for(tags: list[str]) -> int:
    """The colour Finder shows: the last tag that has one."""
    for t in reversed(tags):
        number = t.partition("\n")[2]
        if number.isdigit() and 1 <= int(number) <= 7:
            return int(number)
    return 0


def _read_info(folder: Path) -> bytearray:
    r = _xattr("-px", INFO_KEY, str(folder))
    if r.returncode != 0:
        if "No such xattr" in r.stderr:
            return bytearray(32)
        raise OSError(r.stderr.strip() or "xattr failed")
    info = bytearray.fromhex("".join(r.stdout.split()))
    if len(info) != 32:
        raise OSError(f"{INFO_KEY} is {len(info)} bytes, not 32")
    return info


def read_label(folder: Path) -> int:
    return (_read_info(folder)[9] >> 1) & 7


def write_label(folder: Path, label: int) -> None:
    """Set the label colour. Finder draws no colour from the tag alone when another program wrote
    it: this is what it reads. The rest of the Finder info is kept."""
    info = _read_info(folder)
    info[9] = (info[9] & ~0x0E) | (label << 1)
    r = _xattr("-wx", INFO_KEY, info.hex(), str(folder)) if any(info) else _xattr("-d", INFO_KEY, str(folder))
    if r.returncode != 0 and "No such xattr" not in r.stderr:
        raise OSError(r.stderr.strip() or "xattr failed")


# ── Folders ────────────────────────────────────────────────────────────────────

def project_for_folder(name: str, projects: list[dict]) -> dict | None:
    """The one project a folder in PROJECTS belongs to: its Cubase folder name, else its title."""
    low = name.strip().lower()
    for key in ("cubase_folder_name", "title"):
        hits = [p for p in projects if (p.get(key) or "").strip().lower() == low]
        if hits:
            return hits[0] if len(hits) == 1 else None
    return None


def cue_folders(project_dir: Path):
    """(folder, cue number, episode or None) for each cue folder; never looks inside one."""
    def walk(folder: Path, depth: int, episode):
        children = sorted((c for c in os.scandir(folder) if c.is_dir(follow_symlinks=False)), key=lambda c: c.name)
        for c in children:
            if c.name.startswith(".") or c.name.lower() in SKIP_DIRS:
                continue
            m = CUE_FOLDER.match(c.name)
            if m:
                yield Path(c.path), m.group(1).lower(), episode
            elif depth < MAX_DEPTH:
                ep = EPISODE_FOLDER.match(c.name.strip())
                yield from walk(Path(c.path), depth + 1, int(ep.group(1)) if ep else episode)
    yield from walk(project_dir, 1, None)


def cue_for_folder(name: str, number: str, episode, cues: list[dict]) -> dict | None:
    """The number decides (titles change); the episode, then the title, settle a shared number."""
    hits = [c for c in cues if str(c.get("cue_number") or "").strip().lower() == number]
    if len(hits) > 1 and episode is not None:
        hits = [c for c in hits if c.get("episode") == episode]
    if len(hits) > 1:
        full = name.strip().lower()
        hits = [c for c in hits if full == f"{number} {str(c.get('title') or '').strip().lower()}".strip()]
    return hits[0] if len(hits) == 1 else None


# ── The minute check ───────────────────────────────────────────────────────────

def _worker(url: str, secret: str, body=None):
    req = urllib.request.Request(url, data=None if body is None else json.dumps(body).encode(), headers={
        "Authorization": f"Bearer {secret}", "User-Agent": "ds-monitor", "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=20) as r:
        return json.loads(r.read())


def fetch_stages(secret: str) -> list[dict]:
    projects = _worker(STAGES_URL, secret)["projects"]
    if not isinstance(projects, list):
        raise ValueError("response has no project list")
    return projects


def fetch_version(secret: str) -> str | None:
    """A fingerprint of what fetch_stages returns; None from a Worker that doesn't have it."""
    return _worker(STAGES_URL + "?version=1", secret).get("version")


def report_export(secret: str, body: dict) -> dict:
    return _worker(MIX_PREP_URL, secret, body)


class StageFeed:
    """The project list, shared by the local and Dropbox checks: one small question per
    CHECK_SECONDS, and the full list only when the answer changed or after FULL_SECONDS. The same
    list object comes back while nothing changed."""

    def __init__(self, fetch=fetch_stages, version=fetch_version, clock=time.time):
        self._fetch, self._version, self.clock = fetch, version, clock
        self._lock = threading.Lock()
        self._projects = self._seen = self._asked = self._fetched = None

    def last(self) -> list[dict]:
        """The list as last fetched, without asking DS Scoring."""
        return self._projects or []

    def __call__(self, secret: str) -> list[dict]:
        with self._lock:
            now = self.clock()
            if self._projects is not None and 0 <= now - self._asked < CHECK_SECONDS - 1:
                return self._projects
            # Read before the list: a change in between is then fetched again, not missed.
            version = self._version(secret)
            if self._projects is None or version != self._seen or not 0 <= now - self._fetched < FULL_SECONDS:
                self._projects, self._fetched = self._fetch(secret), now
            self._seen, self._asked = version, now
            return self._projects

    def expire(self):
        """Something just changed: ask again at the next check."""
        with self._lock:
            self._asked = float("-inf")


def enabled(key="cue_folder_colors") -> bool:
    try:
        return json.loads(CONFIG_PATH.read_text()).get(key, True) is not False
    except Exception:
        return True


class CueColors:
    switch = "cue_folder_colors"
    check_seconds = CHECK_SECONDS

    def __init__(self, roots, log, fetch=fetch_stages, read=read_tags, write=write_tags,
                 read_label=read_label, write_label=write_label, clock=time.time):
        self.roots, self.log = [Path(r) for r in roots], log
        self.fetch, self.read, self.write, self.clock = fetch, read, write, clock
        self.read_label, self.write_label = read_label, write_label
        self._done: dict[Path, tuple] = {}  # folder → (stage, inode, checked at)
        self._error = None
        self._last = None  # (project list, when) of the last full look at the folders

    def _log_once(self, message):
        if message != self._error:
            self._error = message
            if message:
                self.log(f"[colors] {message}")

    def check(self) -> int:
        """Bring every cue folder's stage tag up to date. Returns how many folders changed."""
        secret = os.environ.get("DS_MONITOR_SECRET", "").strip()
        if not secret:
            self._log_once("DS_MONITOR_SECRET not set — cue folders aren't coloured")
            return 0
        try:
            projects = self.fetch(secret)
        except Exception as e:
            self._log_once(f"couldn't read stages from DS Scoring ({e}) — folder colours stay as they are")
            return 0
        if not self._due(projects):
            return 0
        problem, changed = self._check(projects)
        self._log_once(problem)
        return changed

    def _due(self, projects) -> bool:
        now = self.clock()
        if self._last and self._last[0] is projects and 0 <= now - self._last[1] < FULL_SECONDS:
            return False
        self._last = (projects, now)
        return True

    def _check(self, projects):
        problem, changed = None, 0
        for root in self.roots:
            try:
                dirs = [d for d in root.iterdir() if d.is_dir() and not d.is_symlink()]
            except OSError as e:
                problem = f"couldn't look in {root} ({e})"
                continue
            for d in dirs:
                project = project_for_folder(d.name, projects)
                if not project:
                    continue
                try:
                    for c in sorted(d.iterdir()):
                        stage = LOCAL_ROOTS.get(c.name.lower())
                        if stage and c.is_dir() and not c.is_symlink():
                            changed += self._colour(c, stage, PLAIN_TAGS, f"{d.name}/")
                except Exception as e:
                    problem = f"{d.name}: {e}"
                try:
                    for folder, number, episode in cue_folders(d):
                        cue = cue_for_folder(folder.name, number, episode, project.get("cues") or [])
                        if cue:
                            changed += self._colour(folder, None if cue.get("omit") else cue.get("stage"))
                except Exception as e:
                    problem = f"{d.name}: {e}"
        return problem, changed

    def _colour(self, folder: Path, stage, replaces=(), where="") -> int:
        """replaces: tags that go when this one is set."""
        if stage == UNTAGGED:
            stage = None
        if stage is not None and stage not in TAGS:
            return 0  # a stage this version doesn't know: leave the folder as it is
        inode, now = folder.stat().st_ino, self.clock()
        last = self._done.get(folder)
        if last and last[:2] == (stage, inode) and 0 <= now - last[2] < RECHECK_SECONDS:
            return 0
        tags = self.read(folder)
        wanted = with_stage([t for t in tags if t not in replaces], stage)
        retag = sorted(wanted) != sorted(tags)
        if not retag:
            wanted = tags
        # An omitted cue that never had a stage tag keeps whatever label it has.
        label = label_for(wanted) if stage or retag else None
        relabel = label is not None and self.read_label(folder) != label
        if retag:
            self.write(folder, wanted)
        if relabel:
            self.write_label(folder, label)
        self._done[folder] = (stage, inode, now)
        if not (retag or relabel):
            return 0
        self.log(f"[colors] {where}{folder.name} → {TAGS[stage][0] if stage else 'no colour'}")
        return 1

    def run_forever(self):
        while True:
            try:
                if enabled() and enabled(self.switch):
                    self.check()
            except Exception as e:
                self._log_once(str(e))
            time.sleep(self.check_seconds)


# ── Dropbox ────────────────────────────────────────────────────────────────────

# Cue folders in a project's Dropbox folder → the stage whose colour they get once files are in,
# whether the cue must have reached that stage, and the tag DS Blueprint's label for a new folder
# leaves (colorForFolder in its main.js), which the colour replaces.
# No stage (Scoring): the cue's own stage, the same colour as its folder in PROJECTS.
# Files arriving in Mix/Prep move the cue to Mixing by themselves, so there the stage has to agree:
# a cue sent back for a new export loses the colour until the new files are in, though the old ones
# are still there.
KINDS = (
    ("Scoring", None, False, "Red\n6"),
    ("Orchestration/Prep", "st_orch", False, "Green\n2"),
    ("Orchestration/Deliveries", "st_orch", False, "Green\n2"),
    ("Rec Prep", "st_rec", False, "Yellow\n5"),
    ("Mix/Prep", "st_mix", True, "Blue\n4"),
    ("Mix/Deliveries", "st_mix", False, "Blue\n4"),
    ("Delivery", "st_del", False, "Orange\n7"),
)
STAGE_ORDER = [UNTAGGED, *TAGS]
SETTLE_SECONDS = 30
EXPORT_LOOK = 1  # a running export is looked at this often
EXPORT_STILL = 2  # and has finished once nothing changed for this long and every file is closed
REPORT_RETRY = 15  # while Dropbox is still uploading
REPORT_GIVE_UP = 30 * 60  # then only the Worker's own 5-minute check is left
OLD_DIRS = {"prev versions", "peaks"}
TWO_MIX = re.compile(r"(?:^|[^a-z0-9])00_2mix\.wav$", re.IGNORECASE)  # as in the Worker's Mix Prep check


def cue_files(folder: Path, number: str, numbers: set[str]) -> list[tuple[str, int, float]]:
    """(path, size, modified) of the files a cue folder holds. Nothing is opened here, so
    online-only files stay online. Hidden and empty files, old versions, and files named after
    another cue of the project don't count."""
    found = []
    for e in os.scandir(folder):
        if e.name.startswith((".", "~$")) or e.name == "Icon\r":
            continue
        if e.is_dir(follow_symlinks=False):
            if e.name.lower() not in OLD_DIRS:
                found += cue_files(Path(e.path), number, numbers)
        elif e.is_file(follow_symlinks=False):
            named = CUE_FOLDER.match(e.name)
            other = named and named.group(1).lower() != number and named.group(1).lower() in numbers
            st = e.stat(follow_symlinks=False)
            if st.st_size and not other:
                found.append((e.path, st.st_size, st.st_mtime))
    return sorted(found)


def unfinished_wav(path: str) -> bool:
    """A WAV whose header doesn't yet give the size the file has. Cubase creates every stem when an
    export starts and closes them all at its end, so files that merely sit still aren't proof.
    Only the first bytes are read, and never of an online-only file (that would download it)."""
    if not path.lower().endswith(".wav"):
        return False
    st = os.stat(path)
    if not st.st_blocks:
        return False
    with open(path, "rb") as f:
        head = f.read(12)
    if head[:4] in (b"RF64", b"BW64"):  # over 4 GB: the size is elsewhere
        return False
    if head[:4] != b"RIFF" or head[8:12] != b"WAVE":
        return True
    return abs(int.from_bytes(head[4:8], "little") + 8 - st.st_size) > 1


def being_written(paths: list[str]) -> bool:
    """Whether a program (Cubase) still has one of these files open for writing. Raises when that
    can't be found out, so nothing is reported."""
    r = subprocess.run(["/usr/sbin/lsof", "-w", "-F", "an", "--", *paths], capture_output=True, text=True, timeout=30)
    if r.returncode not in (0, 1) or (r.stderr.strip() and not r.stdout):
        raise OSError(f"lsof: {r.stderr.strip()[:200]}")
    return any(line in ("aw", "au") for line in r.stdout.splitlines())


class ExportWatch:
    """Tells this Mac once that an export in a Mix/Prep folder has finished, a few seconds after its
    last file is written. Cubase creates all files of a pass at once, keeps them open under their
    final names and closes them together at its end (measured on 2m17-2m22). So an export has
    finished when no file has changed for EXPORT_STILL, every WAV header is complete and no program
    has one open for writing; the 2MIX and at least one stem must be among them.

    DropboxColors names the folders (seen, every CHECK_SECONDS). In between only the folders' own
    times are read; the files are listed each second only in a folder with something new in it."""

    def __init__(self, log, on_export, writing=being_written, clock=time.time):
        self.log, self.on_export, self.writing, self.clock = log, on_export, writing, clock
        self._lock = threading.Lock()
        self._folders: dict[Path, dict] = {}

    def seen(self, folder: Path, number: str, numbers: set[str], files: list) -> None:
        """Files already there when DS Monitor starts aren't an export, unless only just written.
        Renaming files keeps their times, so it isn't one either."""
        newest = newest_wav(files)
        with self._lock:
            f = self._folders.get(folder)
            if not f:
                old = self.clock() - newest > 60
                f = self._folders[folder] = {"told": newest if old else 0, "dir": None, "files": None,
                                             "since": 0, "busy": False, "problem": None}
            f["number"], f["numbers"] = number, numbers
            f["busy"] = f["busy"] or newest > f["told"]

    def look(self) -> None:
        with self._lock:
            folders = list(self._folders.items())
        for folder, f in folders:
            try:
                changed = os.stat(folder).st_mtime_ns
                if changed != f["dir"]:
                    f["dir"], f["busy"] = changed, True
                if f["busy"]:
                    self._look(folder, f)
                f["problem"] = None
            except FileNotFoundError:
                with self._lock:
                    self._folders.pop(folder, None)
            except Exception as e:  # not known to be finished: looked at again
                if str(e) != f["problem"]:
                    f["problem"] = str(e)
                    self.log(f"[export] couldn't check {folder.name}: {e}")

    def _look(self, folder: Path, f: dict) -> None:
        now, files = self.clock(), cue_files(folder, f["number"], f["numbers"])
        if files != f["files"] or now < f["since"]:
            f["files"], f["since"] = files, now
            return
        if now - f["since"] < EXPORT_STILL:
            return
        wavs = [path for path, *_ in files if path.lower().endswith(".wav")]
        newest = newest_wav(files)
        stems = [path for path in wavs if not TWO_MIX.search(path)]
        if newest <= f["told"] or not stems or len(stems) == len(wavs):
            f["busy"] = False  # until the next file arrives
            return
        if any(unfinished_wav(path) for path in wavs) or self.writing(wavs):
            return
        f["told"], f["busy"] = newest, False
        self.on_export(folder, len(stems))

    def run_forever(self) -> None:
        while True:
            self.look()
            time.sleep(EXPORT_LOOK)


def newest_wav(files: list) -> int:
    """In whole seconds: Dropbox keeps no more, so a synced copy isn't newer or older."""
    return max((int(modified) for path, _, modified in files if path.lower().endswith(".wav")), default=0)


class DropboxColors(CueColors):
    """An empty folder keeps the look it has. A colour goes on once the files have stopped
    changing, and comes off when they are gone, the cue is omitted or it is sent back (KINDS)."""
    switch = "dropbox_folder_colors"

    def __init__(self, log, locate=local_dropbox_project, report=report_export, on_moved=lambda name: None,
                 on_export=lambda folder, stems: None, writing=being_written, **kw):
        super().__init__([], log, **kw)
        self.locate, self.report, self.on_moved, self.writing = locate, report, on_moved, writing
        self._files: dict[Path, tuple] = {}  # folder → (files, unchanged since)
        self._reports: dict[Path, dict] = {}  # Mix/Prep folder → its last report
        self.exports = ExportWatch(log, on_export=on_export, writing=writing, clock=self.clock)

    def _due(self, projects) -> bool:
        return True  # files come and go without a change in DS Scoring

    def _report(self, project: dict, root: Path, folder: Path, files: list, stage: str) -> None:
        """Tell the Worker this folder's export is finished. Asked once per set of files and stage
        (it knows a cue set back by hand, and keeps it there), again while Dropbox is uploading."""
        now, key = self.clock(), (files, stage)
        last = self._reports.get(folder)
        if not last or last["key"] != key:
            last = self._reports[folder] = {"key": key, "since": now, "next": now}
        if last["next"] is None or now < last["next"]:
            return
        last["next"] = now + REPORT_RETRY if now - last["since"] < REPORT_GIVE_UP else None
        if any(unfinished_wav(path) for path, *_ in files) or self.writing([path for path, *_ in files]):
            return
        nfc = lambda p: unicodedata.normalize("NFC", Path(p).as_posix())
        answer = self.report(os.environ.get("DS_MONITOR_SECRET", "").strip(), {
            "project_id": project["id"], "folder": nfc(folder.relative_to(root)),
            "files": [{"path": nfc(Path(path).relative_to(folder)), "size": size} for path, size, _ in files]})
        if answer.get("waiting"):
            return
        last["next"] = None
        if answer.get("moved"):
            self.log(f"[stage] {folder.name}: export finished → Mixing")
            self.on_moved(folder.name)

    def _filled(self, folder: Path, kind: str, number: str, numbers: set[str]) -> bool | None:
        """None while files are still arriving, or haven't been watched for long enough."""
        files, now = cue_files(folder, number, numbers), self.clock()
        if not files:
            self._files.pop(folder, None)
            return False
        seen = self._files.get(folder)
        if not seen or seen[0] != files or now < seen[1]:
            self._files[folder] = seen = (files, now)
        if now - seen[1] < SETTLE_SECONDS:
            return None
        return kind != "Mix/Prep" or any(TWO_MIX.search(path) for path, *_ in files)

    def _check(self, projects):
        problem, changed = None, 0
        for p in projects:
            base = (p.get("dropbox_base_path") or "").strip()
            if not base.strip("/"):
                continue
            try:
                project_dir = self.locate(base)
            except FileNotFoundError:
                continue  # not synced to this Mac
            except Exception as e:
                problem = f"Dropbox {p.get('title')}: {e}"
                continue
            try:
                for name, stage in DROPBOX_ROOTS:
                    if (project_dir / name).is_dir():
                        changed += self._colour(project_dir / name, stage, PLAIN_TAGS, f"Dropbox {p.get('title')}: ")
            except Exception as e:
                problem = f"Dropbox {p.get('title')}: {e}"
            cues = p.get("cues") or []
            numbers = {str(c.get("cue_number") or "").strip().lower() for c in cues}
            for kind, kind_stage, must_reach, placeholder in KINDS:
                try:
                    root = project_dir / kind
                    if not root.is_dir():
                        continue
                    for folder, number, episode in cue_folders(root):
                        cue = cue_for_folder(folder.name, number, episode, cues)
                        if not cue or cue.get("stage") not in STAGE_ORDER:
                            continue
                        stage = kind_stage or cue["stage"]
                        early = STAGE_ORDER.index(cue["stage"]) < STAGE_ORDER.index(stage)
                        off = cue.get("omit") or (must_reach and early)
                        filled = False if off else self._filled(folder, kind, number, numbers)
                        if kind == "Mix/Prep" and early and not cue.get("omit") and p.get("id") \
                                and self._filled(folder, kind, number, numbers):
                            try:
                                self._report(p, root, folder, self._files[folder][0], cue["stage"])
                            except Exception as e:  # the Worker's own check still finds it
                                problem = f"couldn't report the export in {folder.name} ({e})"
                        if kind == "Mix/Prep" and not cue.get("omit"):
                            try:
                                self.exports.seen(folder, number, numbers, cue_files(folder, number, numbers))
                            except Exception as e:
                                problem = f"couldn't check the export in {folder.name} ({e})"
                        if filled is not None:
                            changed += self._colour(folder, stage if filled else None, (placeholder,) if filled else (), f"{kind}/")
                except Exception as e:
                    problem = f"Dropbox {p.get('title')}/{kind}: {e}"
        return problem, changed
