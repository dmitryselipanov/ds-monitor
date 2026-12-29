"""Sort the loose tracks of the open Cubase project into their folders (Sort into Folders).

The plan comes from the saved .cpr (folder_plan.py: each track's output group names its
folder). In Cubase, for each folder: click the folder's tracks (⌘-click adds to the selection),
then drag one of them onto the folder's row. Cubase moves every selected track.

Rules it keeps (like import_select.py):
  - never types: only clicks, ⌘-clicks, drags and scrolls in the track list
  - pauses while the mouse is moved (a drag is let go where it began; the batch is redone),
    brings Cubase back if it leaves the front, stops if the project window goes away
  - with the DS Sort commands installed, each folder is moved on its own: everything folded,
    that folder opened, every other loose track hidden for the moment, so the folder row and
    its tracks fit on screen however many tracks are waiting; all hidden tracks are shown
    again at the end (also when it stops)
  - a folder that still isn't on screen is left out (the log and the result say which)
"""

import time

import AppKit
import Quartz

import front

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


def open_projects() -> set[str]:
    """The names of all projects open in Cubase, also minimised or on another Space."""
    names = set()
    for w in Quartz.CGWindowListCopyWindowInfo(Quartz.kCGWindowListOptionAll, Quartz.kCGNullWindowID) or []:
        name = str(w.get("kCGWindowName", ""))
        if find_window([w]) is not None and " - " in name:
            names.add(name.rsplit(" - ", 1)[1])
    return names


def find_cpr(name: str, hint=None):
    """The saved .cpr of the open project: hint (DS Monitor's last saved project) if its name
    matches, else the newest of that name in the watched folders, else Spotlight's (a project kept
    elsewhere). Cubase's numbered backups are skipped."""
    import re
    import subprocess
    from pathlib import Path
    if hint and Path(hint).stem == name:
        return Path(hint)
    import find_project
    here = find_project.saved_as(name)
    if here:
        return here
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
        if front.bring_to_front(self._window()["kCGWindowOwnerPID"]):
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

    def guard(self, release=None) -> dict:
        # the mouse moved: pause until it rests, then Resumed (the step is redone)
        front.check_mouse(self, self._pointer, Stop, release)
        w = self._window()
        front.keep_front(self, w["kCGWindowOwnerPID"], Stop)      # brings Cubase back if it slipped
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
        # moved by hand meanwhile: let go where the drag began (the tracks stay put), pause
        self.guard(release=lambda: self._post(Quartz.kCGEventLeftMouseUp, a))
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


def in_folder(rs: list[dict], path: tuple) -> list[dict]:
    """The track rows directly inside folder `path` on screen (its subfolders' rows left out)."""
    r = folder_row(rs, path)
    if r is None:
        return []
    out = []
    for x in rs[rs.index(r) + 1:]:
        if x["level"] <= r["level"]:
            break
        if x["level"] == r["level"] + 1 and not x["folder"]:
            out.append(x)
    return out


def first_channel_edge(rs: list[dict], target: dict, first: str | None) -> dict | None:
    """Where to drop so tracks land above the folder's group/FX channels: the upper part of the
    folder's first channel row (`first`, shown just inside `target`)."""
    if not first or target not in rs:
        return None
    i = rs.index(target)
    for k in range(i + 1, len(rs)):
        r = rs[k]
        if r["level"] <= target["level"]:
            return None
        if r["level"] == target["level"] + 1 and track_list.match_key(r["name"]) == track_list.match_key(first):
            # on the channel's own row, in its upper part: Cubase puts what's dropped above that
            # row, inside its folder. (The line between rows was read as the folder row above,
            # "into the folder", which goes to its end: 4m42's Piano Distorted Randomness.)
            row_h = r["y"] - rs[k - 1]["y"]
            return dict(r, y=r["y"] - row_h * 0.25)
    return None


def open_on_screen(rs: list[dict]) -> set[tuple]:
    """Paths of the folders shown open now (the row after a folder sits deeper). Folders whose
    parents have scrolled off the top can't be placed, so they're left out."""
    out, stack = set(), []
    for i, r in enumerate(rs):
        if not r["folder"]:
            continue
        stack = stack[:r["level"]] + [r["name"]]
        nxt = rs[i + 1] if i + 1 < len(rs) else None
        if len(stack) == r["level"] + 1 and nxt is not None and nxt["level"] > r["level"]:
            out.add(tuple(stack))
    return out


def closed_on_screen(rs: list[dict], paths) -> list[tuple]:
    """Those of `paths` whose folder row is on screen but shown closed."""
    out = []
    for p in paths:
        r = folder_row(rs, p)
        if r is None:
            continue
        k = rs.index(r)
        if k + 1 >= len(rs) or rs[k + 1]["level"] <= r["level"]:
            out.append(p)
    return out


def channels_on_screen(rs: list[dict]) -> list[str]:
    """Group/FX channel rows shown (03a_SNARES DRY …): the end view hides them all."""
    return [r["name"] for r in rs if not r["folder"] and folder_plan.SECTION.match(r["name"])]


def disabled_on_screen(rs: list[dict], disabled) -> list[str]:
    """Rows shown that are disabled tracks (`disabled`: match keys): the end view hides them."""
    return [r["name"] for r in rs if not r["folder"] and track_list.match_key(r["name"]) in disabled]


def finish(ui, cmd, hidden, paths, check=(), note=lambda text: None, folders=(), disabled=()) -> str:
    """The view every sort ends with, whatever happened before: what was hidden for a folder's
    turn shown again, everything folded, `paths` (and their parents) open, disabled tracks,
    group and FX channels hidden (cubase_commands.hide_inactive_filter), and
    every folder (`folders`: names) shown again, closed unless open above: Cubase's "disabled"
    filter also takes a folder whose tracks are all disabled (4m42: WW).
    Cubase reads a preset file when its command arrives, so a file rewritten while commands
    are still queued gives the wrong result (4m42 on 1,846 tracks: the channels stayed). So the
    last four steps come from ONE write (Fold All, Open, Show = hide inactive, Select = show
    the folders) and are only re-sent, never rewritten, when the check fails: `check` folders
    must read open and no group/FX channel or disabled track (`disabled`: match keys) may be on
    screen. Returns a problem, or ""."""
    names = sorted({part for p in paths for part in p})

    def look(fn, default=None):
        # reading the screen pauses for the mouse and stops on Stop: after a stop, carry on
        # without reading (the commands go over MIDI and need neither)
        try:
            return fn()
        except (Stop, front.Resumed):
            return default

    def settle(before, wait, limit):
        time.sleep(wait)
        if before is not None:
            look(lambda: ui.wait_change(before, limit))

    try:
        if hidden:
            before = look(ui.signature)
            cubase_commands.write_presets(show_names=sorted(hidden))
            cmd.run(cubase_commands.SHOW, wait=0)
            settle(before, 0.5, 2.0)
            time.sleep(1.0)              # Show read by Cubase before its file changes again
        cubase_commands.write_presets(open_names=names, hide_inactive=True,
                                      select_shows=sorted(set(folders)) if folders else None)
    except Exception as e:
        return f"Couldn't set the view ({e}): Show All Tracks in Cubase."
    problem = ""
    for slow in (1, 2, 3):
        try:
            before = look(ui.signature)
            cmd.run(cubase_commands.FOLD_ALL, wait=0.2 * slow)
            if names:
                cmd.run(cubase_commands.OPEN, wait=0.2 * slow)
            cmd.run(cubase_commands.SHOW, wait=0.3 * slow)
            if folders:
                cmd.run(cubase_commands.SELECT, wait=0)
            settle(before, 0.5 * slow, 2.0 * slow)
        except Exception as e:
            problem = f"Couldn't set the view ({e}): Show All Tracks in Cubase."
            continue
        rs = look(ui.rows)
        if rs is None:                   # can't read the screen (stopped): trust the commands
            return ""
        shut, chans = closed_on_screen(rs, check), channels_on_screen(rs)
        off = disabled_on_screen(rs, disabled)
        if not shut and not chans and not off:
            return ""
        problem = " ".join(filter(None, [
            "Left closed: " + ", ".join(" › ".join(p) for p in shut) + "." if shut else "",
            f"Group/FX channels still shown ({', '.join(chans[:3])}…)." if chans else "",
            f"Disabled tracks still shown ({', '.join(off[:3])}…)." if off else ""]))
        note(f"{problem} Setting the view again, slower." if slow < 3 else problem)
    return problem + " Set the view by hand."


def sort(ui, moves: list[dict], only_one=False, note=lambda text: None, cmd=None,
         project: dict | None = None, open_after=None) -> dict:
    """Move the planned tracks, folder by folder. cmd: cubase_commands.Commands, to fold the
    list and bring each folder into view first (without it, folders must already be on
    screen). project (folder_plan.read): with it, tracks land above the folder's group/FX
    channels (the folder is opened with its own visible instruments and all but its first
    channel hidden for the moment). open_after: folders (paths) to leave open at the end,
    with those the tracks went to; None (unknown): the folders open on screen when the sort
    starts. Returns {"moved": [names], "left": [(name, why)],
    "stopped": ""}."""
    out = {"moved": [], "left": [], "stopped": ""}
    hidden: set[str] = set()             # loose tracks hidden for a folder's turn
    dropped: set[int] = set()            # moves (id) a drag let go of (a pause may cut its check)
    gone: set[int] = set()               # moves (id) seen to have left where they were
    tracks = (project or {}).get("tracks", [])
    never = {t["name"] for t in tracks if t.get("hidden")}   # hidden somewhere: leave as is
    # names with a copy shown in the saved file: the only ones shown again at the end. The
    # others were hidden when it was saved (Dmitry's hide-disabled preset: 4m42's PERC channels
    # and disabled tracks) and showing a folder by name brings them back, so a folder's turn
    # hides them again by name, and they stay hidden.
    visible = {t["name"] for t in tracks if not t.get("hidden")}
    try:
        if cmd and open_after is None:
            open_after = open_on_screen(ui.rows(0))
        by_dest: dict[tuple, list] = {}
        if cmd:
            # every planned track, on screen or not: each folder's turn brings its own into view
            for m in moves:
                if m["dest"]:
                    by_dest.setdefault((m["dest"], m.get("src")), []).append(m["name"])
                elif m["why"] != "unticked":
                    out["left"].append((m["name"], m["why"]))
        else:
            rs = ui.rows(0)
            for m in moves:              # inside a folder: needs the commands to open it
                if m.get("src") and m["dest"]:
                    out["left"].append((m["name"], "in another folder: needs the DS Commands remote"))
            moves = [m for m in moves if not m.get("src")]
            pairs = track_list.pair(track_list.loose(rs), moves)
            if not pairs:
                out["stopped"] = "No loose tracks from the saved project are on screen."
                return out
            for r, m in pairs:
                if m["dest"]:
                    by_dest.setdefault((m["dest"], None), []).append(m["name"])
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


        def inside(dest):
            """(own instruments, group/FX channels) directly in `dest`, hidden ones too."""
            own = [t for t in tracks if t["path"] == dest]     # hidden ones too (see `visible`)
            chans = [t["name"] for t in own if folder_plan.SECTION.match(t["name"])]
            return [t["name"] for t in own if not folder_plan.SECTION.match(t["name"])], chans

        def bring(dest, batch, rest, open_it=False, keep=(), src=None):
            """Show `batch` (and the folder rows), fold everything, open `dest`'s parents (the
            folder itself stays closed: its row is a drop target either way, and open, its own
            tracks would push it off screen) and hide `rest` (loose tracks not moved now).
            src: the folder the batch is in (re-routed tracks), opened too."""
            before = ui.signature()
            cubase_commands.write_presets(show_names=list(batch) + list(dest) + list(keep)
                                          + list(src or ()))
            cmd.run(cubase_commands.SHOW, wait=0.35)     # let Cubase read it before the rewrite
            opened = list(dest if open_it else dest[:-1]) + list(src or ())
            cubase_commands.write_presets(open_names=opened, hide_names=rest)
            hidden.update(n for n in rest if not tracks or n in visible)
            cmd.run(cubase_commands.FOLD_ALL, wait=0)
            if rest:
                cmd.run(cubase_commands.SHOW, wait=0)    # now hides `rest`
            cmd.run(cubase_commands.OPEN, wait=0)
            ui.wait_change(before)
            return ui.rows()

        for (dest, src), names in by_dest.items():
            where = " › ".join(dest)
            if not cmd:                  # without the commands: what's on screen, as it is
                rs = ui.rows()
                check(rs)
                pairs = [(r, m) for r, m in track_list.pair(track_list.loose(rs), moves)
                         if m["dest"] == dest]
                target = folder_row(rs, dest)
                if target is None:
                    out["left"] += [(n, f"{where} isn't on screen") for n in names]
                    continue
                if not pairs:
                    out["left"] += [(n, "no longer outside a folder on screen") for n in names]
                    continue
                if only_one:
                    pairs = pairs[:1]
                for i, (r, m) in enumerate(pairs):
                    ui.click(r, add=i > 0)
                note(f"{len(pairs)} → {where}")
                before = ui.signature()
                ui.drag(pairs[0][0], target)
                ui.wait_change(before, 0.8)
                dragged += pairs
                if only_one:
                    break
                continue
            # with the commands: the folder row and (a batch of) its tracks alone on screen;
            # a batch that doesn't fit with the folder row is halved until it does
            # the other loose tracks out of the way (those inside folders stay in theirs, folded)
            elsewhere = list(dict.fromkeys(m["name"] for m in moves
                                           if not m.get("src") and m["name"] not in names))
            own, chans = inside(dest)
            first = chans[0] if chans and project else None
            # the folder opened to drop above its first channel: its own instruments and the
            # other channels hidden meanwhile (names hidden anywhere in the file are left alone)
            clear = [n for n in own + chans[1:] if n not in names] if first else []
            # re-routed tracks: their folder opened, its other tracks hidden meanwhile
            src_clear = [t["name"] for t in tracks if src and t["path"] == src
                         and t["name"] not in names]
            # the folders opened above them: their own tracks and channels out of the way too
            # (4m42: opening CINEPERC opens ORCHESTRAL, whose ~45 channels pushed HARP & PIANO
            # off screen; SYNTHETICS & DESIGN's pushed PERC's first channel off, so D2 Snares
            # went to the folder's end, below its channels)
            above = {p[:i] for p in (dest, src) if p for i in range(1, len(p))} - {dest, src}
            anc_clear = [t["name"] for t in tracks if t["path"] in above
                         and t["name"] not in names and t["name"] != first]
            pool = (lambda rs, src=src: in_folder(rs, src)) if src else track_list.loose
            pending, size, went = list(names), len(names), []
            missing_seen = ["", where]

            def turn(batch, later):
                """One batch: bring it on screen with the folder row, drag, count. Redone from
                the start after a pause (front.Resumed); tracks dropped before the pause count."""
                from collections import Counter
                key = track_list.match_key
                # earlier batches of this folder are inside it now: out of the way too
                rest = [n for n in elsewhere + later if (n not in never or n in later)
                        and n not in batch] + clear + \
                    src_clear + anc_clear + [n for n in went if n not in batch]
                rs = bring(dest, batch, rest, open_it=bool(first), keep=[first] if first else [],
                           src=src)
                found = lambda rs: folder_row(rs, dest) if not src or folder_row(rs, src) else None
                target = found(rs)
                for _ in range(3):           # Cubase may still be applying the commands: look again
                    if target is not None:
                        break
                    time.sleep(0.5)
                    rs = ui.rows()
                    target = found(rs)
                edge = first_channel_edge(rs, target, first) if target else None
                if (target is None or (first and edge is None)) and size > 1:
                    return "halve"
                if target is not None and first and edge is None:
                    # never at the folder's end, below its group/FX channels: left where it is
                    out["left"] += [(n, f"{first} (the top channel of {where}) wasn't on screen to "
                                     "drop above it: left where it is") for n in batch]
                    return "done"
                if target is None:
                    seen = ", ".join(f'{"  " * r["level"]}{r["name"]}' for r in rs if r["folder"]) or "none"
                    lost = " › ".join(src) if src and folder_row(rs, dest) is not None else where
                    note(f"{lost} not found; folders read (indent = level): {seen}")
                    missing_seen[:] = [seen, lost]
                    return "missing"
                # only this batch is planned to be on screen: match against it alone, so a
                # near-namesake bound elsewhere ("PRIM Vln Sus (D)") can't take a row
                # (every copy of a name, though: showing it by name shows them all, and the
                # one to move is told from an empty or unticked one by its place in the list)
                copies = [m for m in moves if m["name"] in batch and m.get("src") == src
                          and id(m) not in gone]
                mine = [m for m in copies if m["dest"] == dest]
                loose = pool(rs)
                shown = Counter(key(r["name"]) for r in loose)
                # dropped before a pause cut the check short: moved if there are that many fewer
                for k in {key(m["name"]) for m in mine if id(m) in dropped}:
                    sent = [m for m in mine if id(m) in dropped and key(m["name"]) == k]
                    if shown[k] <= sum(1 for m in copies if key(m["name"]) == k) - len(sent):
                        gone.update(id(m) for m in sent)
                        out["moved"] += [m["name"] for m in sent]
                copies = [m for m in copies if id(m) not in gone]
                mine = [m for m in mine if id(m) not in gone]
                paired = track_list.pair(loose, copies)
                have = Counter(key(m["name"]) for m in copies)
                found_n = Counter(key(m["name"]) for _, m in paired)
                want = Counter(key(m["name"]) for m in mine)
                # some copies stay and not all are on screen (one deleted since the save?): which
                # is which can't be told, so none is touched
                unsure = {k for k in want if want[k] < have[k]
                          and (found_n[k] != have[k] or shown[k] > have[k])}
                if unsure:
                    out["left"] += [(m["name"], f"{have[key(m['name'])]} tracks have this name, "
                                     f"{shown[key(m['name'])]} on screen: save, then Rescan")
                                    for m in mine if key(m["name"]) in unsure]
                ids = {id(m) for m in mine if key(m["name"]) not in unsure}
                pairs = [(r, m) for r, m in paired if id(m) in ids]
                if not pairs:
                    out["left"] += [(n, f"no longer in {' › '.join(src)} on screen" if src else
                                     "no longer outside a folder on screen") for n in batch
                                    if n not in out["moved"] and key(n) not in unsure]
                    return "done"
                if only_one:
                    pairs = pairs[:1]
                for i, (r, m) in enumerate(pairs):
                    ui.click(r, add=i > 0)
                note(f"{len(pairs)} → {where}" + (f", above {first}" if edge else ""))
                before = ui.signature()
                ui.drag(pairs[0][0], edge or target)      # above the channels, else at the end
                dropped.update(id(m) for _, m in pairs)
                went.extend(m["name"] for _, m in pairs)
                ui.wait_change(before, 0.8)
                # checked now, before the next turn hides some of them, by counting: a track
                # of the same name that stays put (unticked) mustn't make a moved one look stuck
                had = Counter(key(r["name"]) for r in loose)
                now = Counter(key(r["name"]) for r in pool(ui.rows()))
                sent = Counter(key(m["name"]) for _, m in pairs)
                for _, m in pairs:
                    k = key(m["name"])
                    if now[k] > had[k] - sent[k]:
                        out["left"].append((m["name"], "still outside the folder after the drag"))
                    else:
                        gone.add(id(m))
                        out["moved"].append(m["name"])
                return "done"

            pauses = 0
            while pending:
                batch, later = pending[:size], pending[size:]
                try:
                    r = turn(batch, later)
                except front.Resumed:                     # the mouse moved: this batch again
                    pauses += 1
                    if pauses > front.RESUMES:
                        raise Stop("Stopped: the mouse kept moving.")
                    continue
                if r == "halve":
                    size = max(1, size // 2)
                    continue
                if r == "missing":
                    out["left"] += [(n, f"{missing_seen[1]} isn't on screen (folders read: {missing_seen[0]})")
                                    for n in pending]
                    break
                pending = later
                if only_one:
                    break
            if only_one and dragged:
                break
        if dragged:
            check(ui.rows())
    except Stop as e:
        out["stopped"] = str(e)
    finally:
        if cmd:
            # always the same ending, stopped or not: every folder shown, those with data and
            # those the tracks went to open, the rest closed, inactive tracks and channels hidden
            dest_of = {m["name"]: m["dest"] for m in moves if m["dest"]}
            check = set(open_after or ()) | {dest_of[n] for n in out["moved"] if n in dest_of}
            check |= {p[:i] for p in check for i in range(1, len(p))}
            # folders shown again (WW: all disabled, so the hide preset takes the folder too),
            # only those that end closed: showing an open one brings back what's hidden inside
            # it (4m42: PERC's channels). Closed, what comes back inside stays out of sight.
            # Presets know folders by name only, so a name an open folder has too is left out
            # (1m09: ENSEMBLE of BRASS brought back every disabled track in WW's).
            opened = {p[-1] for p in check}
            every = [f["path"][-1] for f in (project or {}).get("folders", [])
                     if f["path"][-1] not in opened
                     and (len(f["path"]) == 1 or f["path"][:-1] in check)]
            # checked open afterwards: only where tracks went (they hold one at least). A folder
            # open with everything in it hidden reads as closed on screen: no false alarm.
            went_to = {dest_of[n] for n in out["moved"] if n in dest_of}
            key = track_list.match_key
            disabled = {key(t["name"]) for t in tracks if t.get("disabled")} - \
                       {key(t["name"]) for t in tracks if not t.get("disabled")}
            problem = finish(ui, cmd, hidden, check, went_to, note, folders=every, disabled=disabled)
            if problem:
                out["stopped"] = (out["stopped"] + " " if out["stopped"] else "") + problem
    return out


def run(cpr, only_one=False, note=lambda text: None, moves=None) -> dict:
    """sort() on the open project. moves: the plan (default: folder_plan's for the saved cpr)."""
    from pathlib import Path
    cpr = Path(cpr)
    project = folder_plan.read(cpr.read_bytes())
    moves = moves if moves is not None else folder_plan.plan_for(cpr)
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
        return sort(ui, moves, only_one, note, cmd, project=project,
                    open_after=folder_plan.used_folders(project, moves))
    finally:
        ui.close()
        if cmd:
            cmd.close()


if __name__ == "__main__":
    import sys
    print(run(sys.argv[1], only_one="--one" in sys.argv, note=print))
