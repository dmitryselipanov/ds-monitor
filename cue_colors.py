"""Finder colours on cue folders: each cue's Cubase folder carries its DS Scoring stage as a tag.

Once a minute monitor.py's thread asks the Worker (/monitor-stages) for every running project's
cues, finds their folders in PROJECTS ({Project}/…/{cue} {title}, episodes in EP01 or R1 folders)
and sets a Finder tag named after the stage, in the colour DS Scoring shows (DEFAULT_STATUSES in
ds-scoring's src/app.jsx uses the same ones). The stage always comes from
DS Scoring: nothing here changes a stage, and the director's status is never shown.

Only stage tags are ever added or taken off; any other tag on the folder stays. A cue in Spotting
and an omitted one have no stage tag. A folder is read again every RECHECK_SECONDS, so a stage tag
removed by hand comes back. If DS Scoring can't be reached, the folders keep their colours.

Off switch in ~/.ds-monitor-config.json: "cue_folder_colors": false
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


def enabled() -> bool:
    try:
        return json.loads(CONFIG_PATH.read_text()).get("cue_folder_colors", True) is not False
    except Exception:
        return True


class CueColors:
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
        self._log_once(problem)
        return changed

    def _colour(self, folder: Path, stage) -> int:
        if stage == UNTAGGED:
            stage = None
        if stage is not None and stage not in TAGS:
            return 0  # a stage this version doesn't know: leave the folder as it is
        inode, now = folder.stat().st_ino, self.clock()
        last = self._done.get(folder)
        if last and last[:2] == (stage, inode) and 0 <= now - last[2] < RECHECK_SECONDS:
            return 0
        tags = self.read(folder)
        wanted = with_stage(tags, stage)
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
        self.log(f"[colors] {folder.name} → {TAGS[stage][0] if stage else 'no colour'}")
        return 1

    def run_forever(self):
        while True:
            try:
                if enabled():
                    self.check()
            except Exception as e:
                self._log_once(str(e))
            time.sleep(CHECK_SECONDS)
