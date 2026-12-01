"""Sort the loose tracks of the open Cubase project into their folders (Sort into Folders).

The plan comes from the saved .cpr (folder_plan.py: each track's output group names its
folder). In Cubase, for each folder: click the folder's tracks (⌘-click adds to the selection),
then drag one of them onto the folder's row. Cubase moves every selected track.

Rules it keeps (like import_select.py):
  - never types: only clicks, ⌘-clicks, drags and scrolls in the track list
  - stops if the mouse is moved, Cubase leaves the front, or the project window goes away
  - a folder that isn't on screen is left out (the log and the result say which)
"""

import time

import AppKit
import Quartz

import cubase_commands
import folder_plan
import track_list
from import_select import Stop, load_image, capture

PROJECT_WINDOW = "Cubase Pro Project"
LEFT_PART = 0.4            # the track list is within the left 40% of the window


def find_window(windows, project: str | None = None) -> dict | None:
    for w in windows:
        name = str(w.get("kCGWindowName", ""))
        if (str(w.get("kCGWindowOwnerName", "")).startswith("Cubase") and name.startswith(PROJECT_WINDOW)
                and (project is None or name.endswith(f" - {project}"))):
            return w
    return None


def open_project_name() -> str | None:
    """The name of the project Cubase is showing ("3m39 Hunger Strike"), from its window title."""
    w = find_window(Quartz.CGWindowListCopyWindowInfo(
        Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or [])
    if w is None:
        return None
    name = str(w.get("kCGWindowName", ""))
    return name.rsplit(" - ", 1)[1] if " - " in name else None


def find_cpr(name: str, hint=None):
    """The saved .cpr of the open project: hint (DS Monitor's last saved project) if its name
    matches, else Spotlight's newest file of that name (Cubase's numbered backups skipped)."""
    import re
    import subprocess
    from pathlib import Path
    if hint and Path(hint).stem == name:
        return Path(hint)
    try:
        found = subprocess.run(["/usr/bin/mdfind", "-name", f"{name}.cpr"], capture_output=True,
                               text=True, timeout=10).stdout.split("\n")
    except Exception:
        return None
    paths = [Path(p) for p in found if p.endswith(f"/{name}.cpr") and Path(p).exists()
             and "/Auto Saves/" not in p and not re.search(r"-\d{2}\.cpr$", p)]
    return max(paths, key=lambda p: p.stat().st_mtime, default=None)


class ProjectWindow:
    """The project window: pictures of it, its track list, and mouse events."""

    def __init__(self, project: str, folder_names, track_names):
        if not Quartz.CGPreflightScreenCaptureAccess():
            Quartz.CGRequestScreenCaptureAccess()
            raise Stop("DS Monitor needs Screen Recording (System Settings › Privacy & Security), "
                       "then a restart.")
        if not Quartz.CGPreflightPostEventAccess():
            Quartz.CGRequestPostEventAccess()
            raise Stop("DS Monitor needs Accessibility (System Settings › Privacy & Security).")
        self.project = project
        self.folder_names, self.track_names = set(folder_names), set(track_names)
        self.mouse = None
        self.x0 = None              # where level-0 names start, once found
        self.scale = 2.0
        self.start = self._pointer()
        self._activate()

    # ── window ──
    def _window(self) -> dict:
        w = find_window(Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or [], self.project)
        if w is None:
            raise Stop(f"Cubase isn't showing {self.project}.")
        return w

    def _activate(self):
        pid = self._window()["kCGWindowOwnerPID"]
        app = AppKit.NSRunningApplication.runningApplicationWithProcessIdentifier_(pid)
        app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
        for _ in range(80):
            time.sleep(0.025)
            if self._front() == pid:
                return
        raise Stop("Couldn't bring Cubase to the front.")

    @staticmethod
    def _front():
        for w in Quartz.CGWindowListCopyWindowInfo(
                Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or []:
            if w.get("kCGWindowLayer") == 0:
                return w.get("kCGWindowOwnerPID")
        return None

    @staticmethod
    def _pointer():
        p = Quartz.CGEventGetLocation(Quartz.CGEventCreate(None))
        return p.x, p.y

    def guard(self) -> dict:
        if self.mouse is not None:
            x, y = self._pointer()
            if abs(x - self.mouse[0]) > 12 or abs(y - self.mouse[1]) > 12:
                raise Stop("Stopped because the mouse was moved.")
        w = self._window()
        if self._front() != w["kCGWindowOwnerPID"]:
            raise Stop("Stopped because Cubase is no longer in front.")
        return w

    # ── reading ──
    def _grab(self):
        w = self.guard()
        image = Quartz.CGWindowListCreateImage(
            Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, w["kCGWindowNumber"],
            Quartz.kCGWindowImageBoundsIgnoreFraming)
        if image is None:
            import tempfile
            from pathlib import Path
            path = Path(tempfile.mkdtemp()) / "project.png"
            if not capture(w["kCGWindowNumber"], path):
                raise Stop("Couldn't take a picture of the project window.")
            image = load_image(path)
        self.scale = Quartz.CGImageGetWidth(image) / w["kCGWindowBounds"]["Width"]
        return image

    def _strip(self, image) -> bytes:
        """Some of the track list's pixels (every 4th line of the names), to see it change.
        Sliced from the whole picture's bytes: a cropped CGImage hands back all of them."""
        data = memoryview(Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(image)))
        if self.x0 is None:
            return data.tobytes()[::97]
        row, bpp = Quartz.CGImageGetBytesPerRow(image), Quartz.CGImageGetBitsPerPixel(image) // 8
        s = track_list.LEVEL_STEP * self.scale
        a = int(max(0, self.x0 - s * 4)) * bpp
        b = int(min(Quartz.CGImageGetWidth(image), self.x0 + s * 20)) * bpp
        return b"".join(data[y * row + a:y * row + b] for y in range(0, Quartz.CGImageGetHeight(image), 4))

    def signature(self) -> bytes:
        return self._strip(self._grab())

    def wait_change(self, before: bytes, limit=1.2):
        """Until the track list differs from `before` and has stopped changing (or `limit` s:
        a command that had nothing to do changes nothing)."""
        end = time.time() + limit
        last, still = before, 0
        while time.time() < end:
            time.sleep(0.04)
            now = self._strip(self._grab())
            still = still + 1 if now == last else 0
            if now != before and still >= 3:          # changed, then the same for ~120 ms
                return
            last = now

    def rows(self, wait=0.05) -> list[dict]:
        """The track list's rows as shown now (see track_list.rows)."""
        time.sleep(wait)
        image = self._grab()
        width, height = Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image)
        if self.x0 is None:
            area = (0, 0, width * LEFT_PART, height)
        else:
            s = track_list.LEVEL_STEP * self.scale
            area = (max(0, self.x0 - s * 12), 0, s * 60, height)
        found = track_list.read_bands(image, area)
        if self.x0 is None:
            self.x0 = track_list.name_column(found, self.scale,
                                             self.folder_names | self.track_names)
            if self.x0 is None:
                raise Stop("Couldn't find the track list in the project window.")
        return track_list.rows(found, self.scale, self.folder_names, self.track_names, self.x0)

    # ── events ──
    def _screen_point(self, row) -> tuple[float, float]:
        b = self.guard()["kCGWindowBounds"]
        return b["X"] + (row["x"] + 20 * self.scale) / self.scale, b["Y"] + row["y"] / self.scale

    def _post(self, kind, p, flags=0):
        e = Quartz.CGEventCreateMouseEvent(None, kind, p, Quartz.kCGMouseButtonLeft)
        Quartz.CGEventSetFlags(e, flags)
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, e)

    def _move(self, p):
        self._post(Quartz.kCGEventMouseMoved, p)
        self.mouse = p
        time.sleep(0.01)

    def click(self, row, add=False):
        """Select a track (add: ⌘-click, keeping the others selected)."""
        p = self._screen_point(row)
        self._move(p)
        self.guard()
        flags = Quartz.kCGEventFlagMaskCommand if add else 0
        self._post(Quartz.kCGEventLeftMouseDown, p, flags)
        time.sleep(0.04)
        self._post(Quartz.kCGEventLeftMouseUp, p, flags)
        time.sleep(0.07)               # each click is on another row, so it can't start a rename

    def drag(self, row, onto):
        """Drag a (selected) track onto another row."""
        a, z = self._screen_point(row), self._screen_point(onto)
        self._move(a)
        self.guard()
        self._post(Quartz.kCGEventLeftMouseDown, a)
        time.sleep(0.06)
        steps = 8
        for i in range(1, steps + 1):
            p = (a[0] + (z[0] - a[0]) * i / steps, a[1] + (z[1] - a[1]) * i / steps)
            self._post(Quartz.kCGEventLeftMouseDragged, p)
            self.mouse = p
            time.sleep(0.012)
        time.sleep(0.15)               # let Cubase show where it will drop
        self.guard()
        self._post(Quartz.kCGEventLeftMouseUp, z)
        time.sleep(0.05)

    def close(self):
        if self.mouse is not None:
            x, y = self._pointer()
            if abs(x - self.mouse[0]) <= 12 and abs(y - self.mouse[1]) <= 12:
                Quartz.CGWarpMouseCursorPosition(self.start)


def folder_row(rs: list[dict], dest: tuple) -> dict | None:
    """The row of folder dest (a path) on screen: its name at the right level, under its
    parents."""
    want = [track_list.match_key(n) for n in dest]
    stack: list[str] = []
    for r in rs:
        if r["folder"]:
            stack = stack[:r["level"]] + [track_list.match_key(r["name"])]
            if stack == want:
                return r
    return None


def sort(ui, moves: list[dict], only_one=False, note=lambda text: None, cmd=None) -> dict:
    """Move the planned tracks, folder by folder. cmd: cubase_commands.Commands, to fold the
    list and bring each folder into view first (without it, folders must already be on
    screen). Returns {"moved": [names], "left": [(name,
    why)], "stopped": ""}."""
    out = {"moved": [], "left": [], "stopped": ""}
    try:
        rs = ui.rows(0)
        pairs = track_list.pair(track_list.loose(rs), moves)
        if not pairs:
            out["stopped"] = "No loose tracks from the saved project are on screen."
            return out
        by_dest: dict[tuple, list] = {}
        for r, m in pairs:
            if m["dest"]:
                by_dest.setdefault(m["dest"], []).append(m["name"])
            else:
                out["left"].append((m["name"], m["why"]))
        dragged: list[tuple[dict, dict]] = []      # checked at the next look

        def check(rs):
            loose = [track_list.match_key(r["name"]) for r in track_list.loose(rs)]
            for r, m in dragged:
                if track_list.match_key(m["name"]) in loose and \
                        sum(1 for x in dragged if x[1]["name"] == m["name"]) == 1:
                    out["left"].append((m["name"], "still outside the folder after the drag"))
                else:
                    out["moved"].append(m["name"])
            dragged.clear()

        for dest, names in by_dest.items():
            if cmd:
                # fold everything, then open the folder and its parents, so the list is short
                cubase_commands.write_presets(open_names=dest, show_names=dest)
                before = ui.signature()
                cmd.run(cubase_commands.FOLD_ALL, wait=0)
                cmd.run(cubase_commands.OPEN, wait=0)
                ui.wait_change(before)
            rs = ui.rows()
            check(rs)
            if cmd and folder_row(rs, dest) is None:
                before = ui.signature()
                cmd.run(cubase_commands.SHOW, wait=0)        # hidden (empty, in a data view)
                cmd.run(cubase_commands.OPEN, wait=0)
                ui.wait_change(before)
                rs = ui.rows()
            pairs = [(r, m) for r, m in track_list.pair(track_list.loose(rs), moves)
                     if m["dest"] == dest]
            target = folder_row(rs, dest)
            if target is None:
                out["left"] += [(n, f"{' › '.join(dest)} isn't on screen") for n in names]
                continue
            if not pairs:
                out["left"] += [(n, "no longer outside a folder on screen") for n in names]
                continue
            if only_one:
                pairs = pairs[:1]
            for i, (r, m) in enumerate(pairs):
                ui.click(r, add=i > 0)
            note(f"{len(pairs)} → {' › '.join(dest)}")
            before = ui.signature()
            ui.drag(pairs[0][0], target)
            ui.wait_change(before, 0.8)
            dragged += pairs
            if only_one:
                break
        if dragged:
            check(ui.rows())
    except Stop as e:
        out["stopped"] = str(e)
    return out


def run(cpr, only_one=False, note=lambda text: None, moves=None) -> dict:
    """sort() on the open project. moves: the plan (default: folder_plan's for the saved cpr)."""
    from pathlib import Path
    cpr = Path(cpr)
    project = folder_plan.read(cpr.read_bytes())
    moves = moves if moves is not None else folder_plan.plan(project)
    try:
        ui = ProjectWindow(cpr.stem, {f["path"][-1] for f in project["folders"]},
                           {t["name"] for t in project["tracks"]})
    except Stop as e:
        return {"moved": [], "left": [], "stopped": str(e)}
    cmd = None
    if cubase_commands.installed():
        try:
            cmd = cubase_commands.Commands()
        except Exception as e:
            note(f"Without folding: {e}")
    try:
        return sort(ui, moves, only_one, note, cmd)
    finally:
        ui.close()
        if cmd:
            cmd.close()


if __name__ == "__main__":
    import sys
    print(run(sys.argv[1], only_one="--one" in sys.argv, note=print))
