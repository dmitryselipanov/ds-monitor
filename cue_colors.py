"""Finder colours on cue folders: each cue's Cubase folder carries its DS Scoring stage as a tag.

Once a minute monitor.py's thread asks the Worker (/monitor-stages) for every running project's
cues, finds their folders in PROJECTS ({Project}/…/{cue} {title}, episodes in EP01 or R1 folders)
and sets a Finder tag named after the stage, in the colour DS Scoring shows (DEFAULT_STATUSES in
ds-scoring's src/app.jsx uses the same ones). The stage always comes from
DS Scoring: nothing here changes a stage, and the director's status is never shown.

Only stage tags are ever added or taken off; any other tag on the folder stays. A cue in Spotting
and an omitted one have no stage tag. A folder is read again every RECHECK_SECONDS, so a stage tag
removed by hand comes back. If DS Scoring can't be reached, the folders keep their colours.

DropboxColors does the same for the cue folders in the projects' Dropbox folders, where a colour
means the files are there: see KINDS.

Off switches in ~/.ds-monitor-config.json: "cue_folder_colors": false (everything),
"dropbox_folder_colors": false (Dropbox only)
"""

from __future__ import annotations

import json
import os
import plistlib
import re
import subprocess
import time
import urllib.request
from pathlib import Path

from video_publisher import local_dropbox_project

STAGES_URL = "https://ds-note-worker.drumadima.workers.dev/monitor-stages"
CONFIG_PATH = Path.home() / ".ds-monitor-config.json"
CHECK_SECONDS = 60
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

def fetch_stages(secret: str) -> list[dict]:
    req = urllib.request.Request(STAGES_URL, headers={"Authorization": f"Bearer {secret}", "User-Agent": "ds-monitor"})
    with urllib.request.urlopen(req, timeout=20) as r:
        projects = json.loads(r.read())["projects"]
    if not isinstance(projects, list):
        raise ValueError("response has no project list")
    return projects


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
        problem, changed = self._check(projects)
        self._log_once(problem)
        return changed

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
                    for folder, number, episode in cue_folders(d):
                        cue = cue_for_folder(folder.name, number, episode, project.get("cues") or [])
                        if cue:
                            changed += self._colour(folder, None if cue.get("omit") else cue.get("stage"))
                except Exception as e:
                    problem = f"{d.name}: {e}"
        return problem, changed

    def _colour(self, folder: Path, stage, replaces=(), where="") -> int:
        """replaces: tags the stage's one takes the place of."""
        if stage == UNTAGGED:
            stage = None
        if stage is not None and stage not in TAGS:
            return 0  # a stage this version doesn't know: leave the folder as it is
        inode, now = folder.stat().st_ino, self.clock()
        last = self._done.get(folder)
        if last and last[:2] == (stage, inode) and 0 <= now - last[2] < RECHECK_SECONDS:
            return 0
        tags = self.read(folder)
        wanted = with_stage([t for t in tags if not stage or t not in replaces], stage)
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
# Files arriving in Scoring and Mix/Prep move the cue by themselves (Composed, Mixing), so there
# the stage has to agree: a cue sent back for a new mix or export loses the colour until the new
# files are in, though the old ones are still there.
KINDS = (
    ("Scoring", "st_comp", True, "Red\n6"),
    ("Orchestration/Prep", "st_orch", False, "Green\n2"),
    ("Orchestration/Deliveries", "st_orch", False, "Green\n2"),
    ("Rec Prep", "st_rec", False, "Yellow\n5"),
    ("Mix/Prep", "st_mix", True, "Blue\n4"),
    ("Mix/Deliveries", "st_mix", False, "Blue\n4"),
    ("Delivery", "st_del", False, "Orange\n7"),
)
STAGE_ORDER = [UNTAGGED, *TAGS]
SETTLE_SECONDS = 120
OLD_DIRS = {"prev versions", "peaks"}
TWO_MIX = re.compile(r"(?:^|[^a-z0-9])00_2mix\.wav$", re.IGNORECASE)  # as in the Worker's Mix Prep check


def cue_files(folder: Path, number: str, numbers: set[str]) -> list[tuple[str, int]]:
    """(path, size) of the files a cue folder holds. Names and sizes only: nothing is opened, so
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
            size = e.stat(follow_symlinks=False).st_size
            if size and not other:
                found.append((e.path, size))
    return sorted(found)


class DropboxColors(CueColors):
    """An empty folder keeps the look it has. A colour goes on once the files have stopped
    changing, and comes off when they are gone, the cue is omitted or it is sent back (KINDS)."""
    switch = "dropbox_folder_colors"

    def __init__(self, log, locate=local_dropbox_project, **kw):
        super().__init__([], log, **kw)
        self.locate = locate
        self._files: dict[Path, tuple] = {}  # folder → (files, unchanged since)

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
        return kind != "Mix/Prep" or any(TWO_MIX.search(path) for path, _ in files)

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
            cues = p.get("cues") or []
            numbers = {str(c.get("cue_number") or "").strip().lower() for c in cues}
            for kind, stage, must_reach, placeholder in KINDS:
                try:
                    root = project_dir / kind
                    if not root.is_dir():
                        continue
                    for folder, number, episode in cue_folders(root):
                        cue = cue_for_folder(folder.name, number, episode, cues)
                        if not cue or cue.get("stage") not in STAGE_ORDER:
                            continue
                        early = STAGE_ORDER.index(cue["stage"]) < STAGE_ORDER.index(stage)
                        off = cue.get("omit") or (must_reach and early)
                        filled = False if off else self._filled(folder, kind, number, numbers)
                        if filled is not None:
                            changed += self._colour(folder, stage if filled else None, (placeholder,), f"{kind}/")
                except Exception as e:
                    problem = f"Dropbox {p.get('title')}/{kind}: {e}"
        return problem, changed
