"""Change tracks' outputs in Cubase, the way Dmitry does by hand (fixes from Check Routing).

Per track, through its Channel Settings window (diagnose_channel_ocr.py's pictures of Cubase 15,
2026-12-10: a window titled "Channel Settings : <track> [stereo]", the output field at the top
right of the arrow, and a routing list that opens as a window of its own with a search box):
  1. select the track by name (the DS Sort "Select" command: no clicking in the track list)
  2. open its Channel Settings: Cubase's Edit Channel Settings over the DS Commands MIDI port
     (cubase_commands CC 5), else Dmitry's shortcut ⌥E
  3. check the window's title names the track, and its output field shows the output Check
     Routing reported (another track of the same name would show something else: left alone)
  4. click the output field, click the list's search box, type the group's name
  5. Return when that group is the only entry left, else a click on its row under "Group"
  6. read the output field again: it must show the new group; then close the window
A track that's already on its target counts as done; one that doesn't go through is tried
once more, then left with the reason, and the run goes on to the next.
Moving the mouse pauses it; once the mouse rests it does that track again from the start.
Rules (like the other screen tools): it never presses Tab or Esc, and Return only in the
routing list once its search shows nothing but the target group (Return there picks the
highlighted entry, as by hand: a click on the row didn't take, 2026-12-10); typing happens only
after the search box was clicked; it stops if the mouse is moved, Cubase leaves the front or
a window isn't what it should be. Sends aren't touched. Cubase's Undo takes a change back.

    python3 routing_apply.py "Track name" "12m_SYNTH PADS HIGH DRY" [--now "Stereo Out"]
"""

import difflib
import re
import time

# ── reading (no macOS here: tested with the text read from Dmitry's pictures) ────────────

TITLE = "Channel Settings : "
TOP_ROW = (30, 58)            # points from the window's top: the routing fields' row
LIST_SEARCH_Y = 26            # points from the routing list's top: its search box
LIST_SEARCH_X = 120
CLOSE_BUTTON = (14, 14)       # points from the Channel Settings window's top-left corner
LIST_MIN_HEIGHT = 150         # the routing list window (344 x 900 when it opened)
HEADINGS = {"group", "effect", "outputs", "output", "no bus"}


class Stop(Exception):
    """Stop the whole run; the message says why."""


class Skip(Exception):
    """Leave this track alone; the message says why."""


def key(text: str) -> str:
    """For comparing what was read with a name: case, spaces and the | / I confusion ignored."""
    t = str(text).replace("|", "I").replace("…", "").lower()
    return re.sub(r"[^a-z0-9_]+", "", t)


def is_settings_window(title: str, track: str) -> bool:
    """"Channel Settings : Sketch Piano I [stereo]" is the one for "Sketch Piano I"."""
    if not title.startswith(TITLE):
        return False
    rest = title[len(TITLE):]
    return rest == track or rest.startswith(track + " [")


def reads_as(read: str, name: str) -> bool:
    """Does the field's text show `name`? Long names are cut short in the field."""
    a, b = fold(read), fold(name)
    if not a or not b:
        return False
    if a == b or (len(a) >= 8 and b.startswith(a)):
        return True
    return difflib.SequenceMatcher(None, a, b).ratio() >= 0.9


def output_field(found, scale: float, now: str | None = None, near_x: float | None = None):
    """The output field among the window's text: (text, conf, (x, y, w, h)) or None. The routing
    row holds the input field, an arrow, the output field and the next channel's name; the one
    showing `now` (the output Check Routing reported) wins, else the item after the arrow."""
    row = sorted((f for f in found if TOP_ROW[0] * scale <= f[2][1] + f[2][3] / 2 <= TOP_ROW[1] * scale),
                 key=lambda f: f[2][0])
    if now:
        hits = [f for f in row if reads_as(f[0], now)]
        if len(hits) == 1:
            return hits[0]
    if near_x is not None:                     # where the field was read before
        near = [f for f in row if abs(f[2][0] - near_x) <= 30 * scale]
        if near:
            return min(near, key=lambda f: abs(f[2][0] - near_x))
    for i, f in enumerate(row):
        if f[0].strip() in ("→", "->", "⟶") and i + 1 < len(row):
            return row[i + 1]
    return None


def list_rows(found, scale: float) -> list[dict]:
    """The routing list's entries under their headings: {text, heading, box}, top to bottom.
    The search box (its top line) is left out."""
    items = sorted((f for f in found if f[2][1] > (LIST_SEARCH_Y + 14) * scale),
                   key=lambda f: f[2][1])
    out, heading, head_x = [], None, None
    for text, _, box in items:
        t = text.strip()
        if key(t) in {key(h) for h in HEADINGS} and (head_x is None or box[0] <= head_x + 8 * scale):
            heading, head_x = t, box[0]
            continue
        out.append({"text": t, "heading": heading, "box": box})
    return out


def search_text(found, scale: float) -> str:
    """What the list's search box reads (its magnifying glass and × left out)."""
    words = [f[0].strip() for f in sorted(found, key=lambda f: f[2][0])
             if f[2][1] + f[2][3] / 2 < (LIST_SEARCH_Y + 12) * scale]
    return " ".join(w for w in words if w not in ("X", "x", "×", "O", "Q", "P"))


def fold(text: str) -> str:
    """key(), with O and 0 told apart no longer (reading confuses them: "O6a_PIANO DRY")."""
    return key(text).replace("o", "0")


def similar(a: str, b: str) -> float:
    return difflib.SequenceMatcher(None, fold(a), fold(b)).ratio()


def pick_row(rows: list[dict], target: str) -> dict:
    """The one row that is `target` (as read, allowing for misread characters), preferring the
    Group heading. Raises Skip otherwise, saying what was read."""
    exact = [r for r in rows if fold(r["text"]) == fold(target)]
    if not exact:
        close = [r for r in rows if similar(r["text"], target) >= 0.85]
        exact = close if len(close) == 1 else []
    groups = [r for r in exact if (r["heading"] or "").lower() == "group"]
    pick = groups or exact
    if len(pick) == 1:
        return pick[0]
    seen = ", ".join(f'"{r["text"]}"' for r in rows[:5]) or "nothing"
    if not pick:
        raise Skip(f'"{target}" isn\'t in the routing list (read: {seen})')
    raise Skip(f'"{target}" is in the routing list {len(pick)} times')


def parse_described(text: str) -> tuple[list[tuple], int, int]:
    """The text diagnose_channel_ocr.py wrote back into found items (for tests)."""
    lines = text.splitlines()
    size = next(l for l in lines if " px, " in l)
    w, h = (int(v) for v in re.match(r"(\d+) x (\d+)", size).groups())
    found = []
    for l in lines:
        m = re.match(r"^(\d+)\s+(\d+)\s+([\d.]+)\s{2}(.*)$", l)
        if m:
            found.append((m.group(4), float(m.group(3)), (int(m.group(2)), int(m.group(1)), 0, 16)))
    return found, w, h


# ── doing it (macOS) ─────────────────────────────────────────────────────────────────────

OPEN_KEY = (14, "alt")        # E with ⌥: Dmitry's Edit Channel Settings shortcut


class Cubase:
    """Cubase's windows: pictures of them, their text, and mouse and keyboard events."""

    def __init__(self, project: str | None = None):
        import Quartz
        self.Q, self.project = Quartz, project
        if not Quartz.CGPreflightScreenCaptureAccess():
            Quartz.CGRequestScreenCaptureAccess()
            raise Stop("DS Monitor needs Screen Recording (System Settings › Privacy & Security), then a restart.")
        if not Quartz.CGPreflightPostEventAccess():
            Quartz.CGRequestPostEventAccess()
            raise Stop("DS Monitor needs Accessibility (System Settings › Privacy & Security).")
        self.mouse = None
        self.start = self._pointer()
        self.pid = self._project()["kCGWindowOwnerPID"]
        self._activate()

    def windows(self) -> list[dict]:
        Q = self.Q
        return [w for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly, Q.kCGNullWindowID) or []
                if str(w.get("kCGWindowOwnerName", "")).startswith("Cubase")]

    def _project(self) -> dict:
        w = next((w for w in self.windows() if str(w.get("kCGWindowName", "")).startswith("Cubase Pro Project")), None)
        if w is None:
            raise Stop("Cubase isn't showing a project.")
        if not shows_project(str(w.get("kCGWindowName", "")), self.project):
            raise Stop(f"Cubase isn't showing {self.project}. Check Routing again.")
        return w

    def _activate(self):
        import front
        if not front.bring_to_front(self.pid):
            raise Stop("Couldn't bring Cubase to the front.")

    def _front(self):
        Q = self.Q
        for w in Q.CGWindowListCopyWindowInfo(Q.kCGWindowListOptionOnScreenOnly, Q.kCGNullWindowID) or []:
            if w.get("kCGWindowLayer") == 0:
                return w.get("kCGWindowOwnerPID")
        return None

    def _pointer(self):
        p = self.Q.CGEventGetLocation(self.Q.CGEventCreate(None))
        return p.x, p.y

    def guard(self):
        import front
        front.check_mouse(self, self._pointer, Stop)     # moved: pause, then Resumed (redo)
        front.keep_front(self, self.pid, Stop)          # brings Cubase back if it slipped

    def wait_window(self, test, seconds=2.5) -> dict | None:
        end = time.time() + seconds
        while time.time() < end:
            for w in self.windows():
                if test(w):
                    return w
            time.sleep(0.05)
        return None

    def read(self, w, area_pt=None) -> tuple[list, float]:
        """The text in window `w` (or in area_pt = x, y, w, h points of it), and its scale."""
        from import_select import read_cgimage
        Q = self.Q
        self.guard()
        image = Q.CGWindowListCreateImage(Q.CGRectNull, Q.kCGWindowListOptionIncludingWindow,
                                          w["kCGWindowNumber"], Q.kCGWindowImageBoundsIgnoreFraming)
        if image is None:
            raise Skip("couldn't take a picture of its window")
        scale = Q.CGImageGetWidth(image) / w["kCGWindowBounds"]["Width"]
        area = tuple(v * scale for v in area_pt) if area_pt else None
        return read_cgimage(image, area), scale

    def click_at(self, w, x_pt, y_pt):
        """Click at a point of window `w` (points from its top-left)."""
        Q = self.Q
        b = w["kCGWindowBounds"]
        p = (b["X"] + x_pt, b["Y"] + y_pt)
        Q.CGEventPost(Q.kCGHIDEventTap, Q.CGEventCreateMouseEvent(None, Q.kCGEventMouseMoved, p, 0))
        self.mouse = p
        time.sleep(0.03)
        self.guard()
        for kind in (Q.kCGEventLeftMouseDown, Q.kCGEventLeftMouseUp):
            e = Q.CGEventCreateMouseEvent(None, kind, p, Q.kCGMouseButtonLeft)
            Q.CGEventSetFlags(e, 0)
            Q.CGEventPost(Q.kCGHIDEventTap, e)
            time.sleep(0.03)
        time.sleep(0.05)

    def click_box(self, w, box, scale):
        x, y, bw, bh = box
        self.click_at(w, (x + max(bw, 20 * scale) / 2) / scale, (y + bh / 2) / scale)

    def type(self, text):
        Q = self.Q
        for ch in text:
            if ch in "\r\n\t\x1b":
                continue                         # no Return, Tab or Esc while typing
            self.guard()
            for down in (True, False):
                e = Q.CGEventCreateKeyboardEvent(None, 0, down)
                Q.CGEventSetFlags(e, 0)
                Q.CGEventKeyboardSetUnicodeString(e, len(ch.encode("utf-16-le")) // 2, ch)
                Q.CGEventPost(Q.kCGHIDEventTap, e)
            time.sleep(0.01)
        time.sleep(0.05)                         # the reads that follow wait for the filter

    def press_return(self):
        """Return, to Cubase only: used just in the routing list (see the rules above)."""
        Q = self.Q
        self.guard()
        for down in (True, False):
            e = Q.CGEventCreateKeyboardEvent(None, 36, down)
            Q.CGEventSetFlags(e, 0)
            Q.CGEventPostToPid(self.pid, e)
            time.sleep(0.03)
        time.sleep(0.15)

    def shortcut(self, keycode, mod):
        """Dmitry's own shortcut, sent to Cubase only."""
        Q = self.Q
        self.guard()
        flag = {"alt": Q.kCGEventFlagMaskAlternate, "cmd": Q.kCGEventFlagMaskCommand}[mod]
        for down in (True, False):
            e = Q.CGEventCreateKeyboardEvent(None, keycode, down)
            Q.CGEventSetFlags(e, flag)
            Q.CGEventPostToPid(self.pid, e)
            time.sleep(0.03)

    def close(self):
        if self.mouse is not None:
            x, y = self._pointer()
            if abs(x - self.mouse[0]) <= 12 and abs(y - self.mouse[1]) <= 12:
                self.Q.CGWarpMouseCursorPosition(self.start)


def fix_one(ui, cmd, track: str, target: str, now, note=lambda s: None) -> str:
    """Change `track`'s output to `target`. Returns what happened; raises Skip or Stop."""
    import cubase_commands
    before = {w["kCGWindowNumber"] for w in ui.windows()}
    mine = lambda w: is_settings_window(str(w.get("kCGWindowName", "")), track)
    # its Channel Settings left open (by hand, or by a run that stopped): use that one
    win = next((w for w in ui.windows() if mine(w)), None)
    if win is None:
        cubase_commands.write_presets(select_names=[track])
        cmd.run(cubase_commands.SELECT, wait=0.25)
        # Cubase's Edit Channel Settings over the DS Commands port (no keystroke, no focus
        # needed); ⌥E only if that isn't set up (the remote file not re-imported yet)
        cmd.run(cubase_commands.CHANNEL_SETTINGS, wait=0)
        win = ui.wait_window(mine, 1.5)
        for _ in range(0 if win else 2):
            ui.shortcut(*OPEN_KEY)
            win = ui.wait_window(mine)
            if win is not None:
                note("opened with ⌥E: re-import the Generic Remote file to skip the keystroke")
                break
    if win is None:
        raise Skip("its Channel Settings didn't open (is ⌥E still Edit Channel Settings?)")
    try:
        nows = [now] if isinstance(now, str) else list(now or [])
        field = None
        for i in range(10):                      # a window just opened may not be drawn yet
            if i:
                time.sleep(0.15)
            found, s = ui.read(win, (0, 0, win["kCGWindowBounds"]["Width"], TOP_ROW[1] + 10))
            field = output_field(found, s, target) or next(
                (f for f in (output_field(found, s, n) for n in nows) if f), None) or output_field(found, s)
            if field is not None:
                break
        if field is None:
            raise Skip("couldn't find the output field in its Channel Settings")
        if reads_as(field[0], target):           # fixed already (by hand, or a run before)
            return "already there"
        if nows and not any(reads_as(field[0], n) for n in nows):
            raise Skip(f'its output shows "{field[0]}", not "{" / ".join(nows)}": another track of that name?')
        ui.click_box(win, field[2], s)
        lst = ui.wait_window(lambda w: w["kCGWindowNumber"] not in before and w.get("kCGWindowLayer", 0) > 0
                             and not w.get("kCGWindowName")
                             and w["kCGWindowBounds"]["Height"] >= LIST_MIN_HEIGHT)
        if lst is None:
            raise Skip("clicked the output field but no routing list opened")
        ui.click_at(lst, LIST_SEARCH_X, LIST_SEARCH_Y)       # the search box takes the typing
        ui.type(target)
        top = (0, 0, lst["kCGWindowBounds"]["Width"], min(360, lst["kCGWindowBounds"]["Height"]))
        for _ in range(8):                       # read at once; again while it filters / blinks
            found, ls = ui.read(lst, top)        # (only the top: the search box and first rows)
            typed = search_text(found, ls)
            if reads_as(typed, target) and list_rows(found, ls):
                break
            time.sleep(0.15)
        if not reads_as(typed, target):
            raise Skip(f'typed "{target}" but the search box reads "{typed}"')
        rows = list_rows(found, ls)
        if len(rows) == 1 and similar(rows[0]["text"], target) >= 0.75:
            # Cubase's search left one entry, and it reads (about) as the target: Return picks it
            ui.press_return()
        else:
            ui.click_box(lst, pick_row(rows, target)["box"], ls)
        for _ in range(30):                      # until the list has closed
            if not any(w["kCGWindowNumber"] == lst["kCGWindowNumber"] for w in ui.windows()):
                break
            time.sleep(0.05)
        where = field[2][0]
        read = "?"
        for i in range(8):                       # read at once; again while it redraws
            if i:
                time.sleep(0.15)
            found, s = ui.read(win, (0, 0, win["kCGWindowBounds"]["Width"], TOP_ROW[1] + 10))
            now_field = output_field(found, s, target, near_x=where)
            read = now_field[0] if now_field else "?"
            if now_field and reads_as(read, target):
                break
        else:
            raise Skip(f'picked "{target}" but the output field reads "{read}"')
        note(f"{track} → {target}")
        return "changed"
    finally:
        close_settings(ui, cmd, win, before, note)


def close_settings(ui, cmd, win, before, note=lambda s: None) -> bool:
    """Close the Channel Settings window `win`: Edit Channel Settings again (it toggles, like the
    channel's e button), else its close button. A routing list still open is closed first,
    unchanged, by a click on the window's title bar. False (and a note) if it stays open."""
    import cubase_commands
    is_open = lambda: any(w["kCGWindowNumber"] == win["kCGWindowNumber"] for w in ui.windows())
    gone = lambda limit: next((True for _ in range(int(limit / 0.05)) if not is_open() or time.sleep(0.05)), False)
    try:
        if any(w["kCGWindowNumber"] not in before and w.get("kCGWindowLayer", 0) > 0
               and not w.get("kCGWindowName") and w["kCGWindowBounds"]["Height"] >= LIST_MIN_HEIGHT
               for w in ui.windows()):
            ui.click_at(win, win["kCGWindowBounds"]["Width"] / 2, CLOSE_BUTTON[1])
            time.sleep(0.25)
        if not is_open():
            return True
        cmd.run(cubase_commands.CHANNEL_SETTINGS, wait=0)
        if gone(1.0):
            return True
        ui.click_at(win, *CLOSE_BUTTON)
        if gone(0.8):
            return True
    except Exception as e:                       # Stop, or a pause (Resumed) while closing
        note(f"Channel Settings left open: {e or 'paused'}")
        return False
    note("Channel Settings left open (neither the command nor its close button closed it)")
    return False


def shows_project(title: str, project: str | None) -> bool:
    """Whether a Cubase project window's title is `project`'s (None: any)."""
    return project is None or title.endswith(f" - {project}")


def fix(fixes: list[dict], note=lambda s: None, project: str | None = None) -> dict:
    """fixes: [{"track", "target", "now"}]. One track's trouble (its window didn't open, the list
    didn't, the change couldn't be read back …) leaves that track, after a second try, and
    the run goes on; only the mouse moving, Cubase leaving the front or the project closing
    stop it. Returns {"changed": [...], "already": [...] (on the target before), "left":
    [(track, why)], "stopped": ""}. project: the cue the fixes are for; with another
    one open nothing is changed (track names repeat from cue to cue)."""
    import cubase_commands
    out = {"changed": [], "already": [], "left": [], "stopped": ""}
    if not cubase_commands.installed():
        out["stopped"] = "The DS Sort commands aren't set up in Cubase (see Sort into Folders)."
        return out
    try:
        ui = Cubase(project)
        cmd = cubase_commands.Commands()
    except (Stop, RuntimeError) as e:
        out["stopped"] = str(e)
        return out
    try:
        for f in fixes:
            why = ""
            for attempt in (1, 2):               # a track that didn't go through: once more
                try:
                    import front                 # a pause (mouse moved) redoes it, not a try
                    r = front.retry(lambda: fix_one(ui, cmd, f["track"], f["target"], f.get("now"), note), Stop)
                    out["changed" if r == "changed" else "already"].append(f["track"])
                    why = ""
                    break
                except Skip as e:
                    why = str(e)
                    if attempt == 1:
                        note(f"{f['track']}: {why}; trying once more")
            if why:
                out["left"].append((f["track"], why))
    except Stop as e:                            # the mouse moved, Cubase left the front …
        out["stopped"] = str(e)
    finally:
        ui.close()
        cmd.close()
    return out


if __name__ == "__main__":
    import argparse
    p = argparse.ArgumentParser(description="Change one track's output in the open Cubase project.")
    p.add_argument("track")
    p.add_argument("target")
    p.add_argument("--now", help="the output it has now (as Check Routing reports it)")
    a = p.parse_args()
    print(fix([{"track": a.track, "target": a.target, "now": a.now}], note=print))
