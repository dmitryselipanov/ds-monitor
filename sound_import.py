"""Import a track found in Find a Sound: which .cpr its cue is, and Cubase's Import Tracks from
Project opened on that file. The track is then ticked by the Tracks with Data panel (monitor.py).

Rules it keeps:
  - types only into the file chooser's own path field, and only once macOS says that field has the
    keys and Cubase is in front; the path is read back before Return
  - never presses anything in Import Options: OK is Dmitry's, so nothing is imported by itself
  - when the chooser can't be driven, it stops and says so (Stop.manual: the path can be pasted)
"""

import os
import re
import time
import unicodedata
from pathlib import Path

from import_watch import DIALOG, READING
from sound_find import CUE_NO, fold, norm

CHOOSER = "Select a project to merge"
SKIP_DIRS = {"audio", "auto saves", "edits", "images", "freeze", "track pictures", "backups"}
BACKUP = re.compile(r"-\d{2}$")                          # Cubase's "Cue-01.cpr"
VERSION = re.compile(r"[\s_-]+v\.?\s*(\d+(?:\.\d+)*)\s*$", re.I)

log = lambda msg: None      # monitor.py sets this to its log()


class Stop(Exception):
    """The import can't go on; the message says why. manual: Cubase's file chooser is open and
    waits for the path."""

    def __init__(self, why, manual=False):
        super().__init__(why)
        self.manual = manual


# ── which file ────────────────────────────────────────────────────────────

def version(text) -> tuple:
    """"V1.1" → (1, 1); nothing, "V1" and "1.0" → (1,)."""
    m = re.search(r"\d+(?:\.\d+)*", str(text or ""))
    parts = [int(p) for p in m.group().split(".")] if m else [1]
    while len(parts) > 1 and not parts[-1]:
        parts.pop()
    return tuple(parts)


def split_name(stem: str) -> tuple[str, str, tuple]:
    """"1m02 City Pulse V1.1" → ("1m02", "City Pulse", (1, 1))."""
    stem = stem.strip()
    m = VERSION.search(stem)
    v = version(m.group(1)) if m else (1,)
    stem = stem[:m.start()] if m else stem
    n = CUE_NO.match(stem)
    return (fold(n.group(1)), stem[n.end():].strip(" _-."), v) if n else ("", stem, v)


def film_folders(film: dict, roots) -> list[Path]:
    """The film's folders: directly in a watched folder, or one level down."""
    names = {norm(film.get("title")), norm(film.get("cubase_folder_name"))} - {""}

    def folders(d):
        try:
            return [p for p in Path(d).iterdir() if p.is_dir() and not p.name.startswith(".")]
        except OSError:
            return []
    top = [p for r in roots for p in folders(r)]
    return ([p for p in top if norm(p.name) in names]
            or [p for t in top for p in folders(t) if norm(p.name) in names])


def projects_in(folder: Path) -> list[Path]:
    out = []
    for d, dirs, files in os.walk(folder):
        dirs[:] = [x for x in dirs if x.lower() not in SKIP_DIRS and not x.startswith(".")]
        out += [Path(d) / f for f in files if f.lower().endswith(".cpr") and not f.startswith(".")
                and not BACKUP.search(f[:-4])]
    return out


def cue_file(cue: dict, film: dict, roots, cues=()) -> tuple[Path, str]:
    """(.cpr, note) for a cue; note says when its version had to be guessed. Raises Stop.
    `cues`: every cue known, to tell when episodes share a number."""
    folders = film_folders(film, roots)
    label = f"{cue.get('cue_number') or ''} {cue.get('title') or ''}".strip()
    if not folders:
        raise Stop(f"No folder for {film.get('title') or 'this film'} in the watched folders.")
    files = [(p, *split_name(p.stem)) for f in folders for p in projects_in(f)]
    number, title = fold(cue.get("cue_number")).strip(), norm(cue.get("title"))
    hits = [f for f in files if number and f[1] == number]
    titled = [f for f in hits if title and title in norm(f[2])]
    shared = sum(1 for c in cues if c.get("project_id") == cue.get("project_id")
                 and fold(c.get("cue_number")).strip() == number) > 1
    if titled:
        hits = titled
    elif shared:
        hits = []                    # which episode's can't be told
    if not hits and title:           # renumbered since: only when one cue has that title
        hits = [f for f in files if norm(f[2]) == title]
        if len({f[1] for f in hits}) > 1:
            hits = []
    if not hits:
        raise Stop(f"Couldn't find the Cubase project of {label}.")
    note = ""
    if cue.get("version"):
        same = [f for f in hits if f[3] == version(cue["version"])]
        if not same and len(hits) > 1:
            note = f"no file of version {cue['version']}: newest used"
        hits = same or hits
    return max(hits, key=lambda f: f[0].stat().st_mtime)[0], note


def same_file(a, b) -> bool:
    try:
        return os.path.samefile(a, b)
    except OSError:
        return unicodedata.normalize("NFC", str(a)) == unicodedata.normalize("NFC", str(b))


# ── Cubase's file chooser ─────────────────────────────────────────────────

def import_key(keys: dict) -> tuple[int, int] | None:
    """Import Tracks from Project's own shortcut in shortcuts.cubase_keys()."""
    return next((k for k, name in keys.items()
                 if re.search(r"\btracks?\b.*\bfrom project\b", name, re.I)), None)


def busy(titles) -> bool:
    return any(t in w for w in titles for t in (CHOOSER, READING, DIALOG))


def _wait(test, seconds, sleep=time.sleep):
    for _ in range(max(1, round(seconds / 0.1))):
        got = test()
        if got:
            return got
        sleep(0.1)
    return test()


def open_import(ui, path: Path, key, sleep=time.sleep):
    """From the project window to Import Options with `path` picked. ui: Keys, or a test's."""
    def up(*names):
        return any(n in w for w in ui.titles() for n in names)

    def front():
        if not ui.in_front():
            raise Stop("Cubase left the front.", manual=up(CHOOSER))

    if busy(ui.titles()):
        raise Stop("Cubase already has an import window open. Close it, then try again.")
    if key is None:
        raise Stop("Import Tracks from Project has no key command in Cubase. "
                   "Give it one in Key Commands, under File.")
    if not ui.to_front():
        raise Stop("Couldn't bring Cubase to the front.")
    ui.press(*key)
    if not _wait(lambda: up(CHOOSER), 5, sleep):
        raise Stop("Cubase's Import Tracks from Project didn't open.")
    sleep(0.4)                                   # until the chooser takes keys
    front()
    before = ui.field()
    ui.go_to_folder()
    # a new text field with the keys: the chooser's own search box doesn't count
    if not _wait(lambda: ui.field() is not None and ui.field() != before, 3, sleep):
        raise Stop("Couldn't reach the file chooser's path field.", manual=True)
    front()
    if ui.field():                               # the last path used is still in it
        ui.select_all()
    for ch in str(path):
        front()
        ui.type(ch)
    want = unicodedata.normalize("NFC", str(path))
    if not _wait(lambda: unicodedata.normalize("NFC", ui.field() or "") == want, 2, sleep):
        raise Stop("The file chooser didn't take the path.", manual=True)
    sleep(0.3)                                   # its list of matches catches up
    front()
    ui.enter()
    if not _wait(lambda: ui.field() is None or ui.field() != want or not up(CHOOSER), 3, sleep):
        raise Stop("The file chooser didn't go to the file.", manual=True)
    sleep(0.5)
    if up(CHOOSER):                              # the file is picked: Open is the default button
        front()
        ui.enter()
    if not _wait(lambda: up(READING, DIALOG), 6, sleep):
        raise Stop("Cubase didn't open the file.", manual=up(CHOOSER))


class Keys:
    """The real Cubase."""

    def __init__(self):
        import Quartz
        import import_watch
        self.Q, self.watch = Quartz, import_watch
        if not Quartz.CGPreflightPostEventAccess():
            Quartz.CGRequestPostEventAccess()
            raise Stop("DS Monitor needs Accessibility (System Settings › Privacy & Security).")
        self.pid = import_watch._cubase_pid()
        if self.pid is None:
            raise Stop("Cubase isn't open.")

    def titles(self):
        return self.watch.titles()

    def in_front(self):
        import front
        # macOS may draw the file chooser from its own process: ask who has the keys instead
        return front.front_pid() == self.pid or self._active() == self.pid

    def _active(self):
        from ApplicationServices import (AXUIElementCopyAttributeValue, AXUIElementCreateSystemWide,
                                         AXUIElementGetPid)
        err, app = AXUIElementCopyAttributeValue(AXUIElementCreateSystemWide(), "AXFocusedApplication", None)
        if err or app is None:
            return None
        err, pid = AXUIElementGetPid(app, None)
        return None if err else pid

    def to_front(self):
        import front
        return front.bring_to_front(self.pid)

    def field(self):
        """What the text field with the keys holds; None if no text field has them."""
        from ApplicationServices import AXUIElementCopyAttributeValue, AXUIElementCreateApplication
        app = AXUIElementCreateApplication(self.pid)
        err, el = AXUIElementCopyAttributeValue(app, "AXFocusedUIElement", None)
        if err or el is None:
            return None
        err, role = AXUIElementCopyAttributeValue(el, "AXRole", None)
        if err or str(role) not in ("AXTextField", "AXComboBox", "AXTextArea"):
            return None
        err, value = AXUIElementCopyAttributeValue(el, "AXValue", None)
        return "" if err or value is None else str(value)

    def _key(self, code, flags=0, text=None):
        for down in (True, False):
            e = self.Q.CGEventCreateKeyboardEvent(None, code, down)
            self.Q.CGEventSetFlags(e, flags)
            if text is not None:
                self.Q.CGEventKeyboardSetUnicodeString(e, len(text.encode("utf-16-le")) // 2, text)
            self.Q.CGEventPost(self.Q.kCGHIDEventTap, e)
            time.sleep(0.01)

    def press(self, code, carbon):
        """A Cubase shortcut as shortcuts.py writes it (key code, Carbon modifiers)."""
        import shortcuts as s
        Q = self.Q
        flags = 0
        for bit, flag in ((s.CMD, Q.kCGEventFlagMaskCommand), (s.SHIFT, Q.kCGEventFlagMaskShift),
                          (s.OPTION, Q.kCGEventFlagMaskAlternate), (s.CONTROL, Q.kCGEventFlagMaskControl)):
            flags |= flag if carbon & bit else 0
        self._key(code, flags)

    def go_to_folder(self):
        self._key(5, self.Q.kCGEventFlagMaskCommand | self.Q.kCGEventFlagMaskShift)      # ⇧⌘G

    def select_all(self):
        self._key(0, self.Q.kCGEventFlagMaskCommand)

    def type(self, ch):
        self._key(0, 0, ch)

    def enter(self):
        self._key(36)
