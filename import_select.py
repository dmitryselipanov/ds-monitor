"""Tick tracks in Cubase's "Import Options" dialog (Import Tracks from Project) by name.

Cubase draws that dialog itself and tells macOS nothing about its contents, so this works
from the screen: for each name it types into the dialog's search box, reads the result with
Apple's Vision framework, clicks that one row's checkbox and looks again to see it ticked.

Rules it keeps (diagnose_import_ocr.py's pictures of Cubase 15, 2026-11-30):
  - never presses Return or Esc (OK is the default button; Esc would cancel the dialog)
  - clicks only the search box, its clear button, and a checkbox next to the exact name
  - a name found on several rows: the row that fits what the panel knows (the export's
    same-named tracks in order, else the icon: audio/MIDI, else the folder for synth/sampling
    sections); when that doesn't settle it, every row of that name is ticked (Dmitry sorts
    them out afterwards)
  - pauses while the mouse is moved (then redoes that track's search), brings Cubase back if it
    leaves the front, stops if the dialog closes or Stop is pressed
  - ticked tracks stay in later search results, so a long result list is scrolled through

For speed, neighbouring tracks that start with the same words share one search ("Flute I"
finds every "Flute I …" row), and text is only read when the list's contents matter.

Positions are measured from the "Source Track" / "Destination Track" headers, in points.
"""

import re
import subprocess
import tempfile
import time
from pathlib import Path

import AppKit
import objc
import Quartz

import front
from Foundation import NSURL, NSBundle

# Vision is loaded straight from macOS, so no extra Python package is needed.
NSBundle.bundleWithPath_("/System/Library/Frameworks/Vision.framework").load()

DIALOG = "Import Options"

# offsets in points; x from the left edge of a header's text, y from its middle
SEARCH_DY = -50        # search box
SEARCH_DX = 100        # (from "Source Track") somewhere inside it
CLEAR_DX = 169         # (from "Destination Track") the box's × button
CHECK_DX = 6           # (from "Source Track") middle of the checkboxes
SCROLLBAR_DX = 175.5   # (from "Destination Track") the scrollbar's thumb
LIST_DY = 13           # top of the track list
LIST_BOTTOM = 64       # the list ends this far above the window's bottom edge


class Stop(Exception):
    """Stop the whole run; the message says why."""


class Skip(Exception):
    """Leave this one name alone; the message says why."""


# ── reading a picture ─────────────────────────────────────────────────────

def find_dialog(windows) -> dict | None:
    """The Import Options window among CGWindowList entries, or None."""
    for w in windows:
        if (str(w.get("kCGWindowOwnerName", "")).startswith("Cubase")
                and w.get("kCGWindowName") == DIALOG):
            return w
    return None


def to_pixels(box, width: int, height: int) -> tuple[int, int, int, int]:
    """Vision's box (fractions, origin bottom-left) as x, y, w, h in pixels from the top-left."""
    x, y, w, h = box
    return (round(x * width), round((1 - y - h) * height), round(w * width), round(h * height))


def lines(found: list[tuple]) -> list[list[tuple]]:
    """(text, confidence, (x, y, w, h)) items grouped into screen rows, top to bottom,
    each row left to right."""
    rows = []
    for item in sorted(found, key=lambda f: f[2][1] + f[2][3] / 2):
        mid = item[2][1] + item[2][3] / 2
        if rows:
            last = rows[-1][0][2]
            if abs(mid - (last[1] + last[3] / 2)) < max(last[3], item[2][3]) * 0.6:
                rows[-1].append(item)
                continue
        rows.append([item])
    return [sorted(r, key=lambda f: f[2][0]) for r in rows]


# characters screen reading confuses: l / I / 1 / |, O / 0, and Cyrillic look-alikes
_FOLD = str.maketrans("i1|0авсеорхутнкмб", "lllo" + "abceopxytnkm6")


def match_key(name: str) -> str:
    """A name with the characters screen reading confuses folded together and spaces dropped,
    for comparing what was read with a known track name."""
    return "".join(name.lower().translate(_FOLD).split())


def read_cgimage(image, area=None) -> list[tuple]:
    """All text in the picture (or in area = x, y, w, h of it), with where it is in pixels
    of the whole picture."""
    ox, oy = 0, 0
    if area:
        ox, oy = int(area[0]), int(area[1])
        image = Quartz.CGImageCreateWithImageInRect(
            image, Quartz.CGRectMake(ox, oy, int(area[2]), int(area[3])))
    width, height = Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image)
    request = objc.lookUpClass("VNRecognizeTextRequest").alloc().init()
    request.setRecognitionLevel_(0)              # accurate
    request.setRecognitionLanguages_(["en-US"])
    request.setUsesLanguageCorrection_(False)    # track names aren't sentences
    handler = objc.lookUpClass("VNImageRequestHandler").alloc().initWithCGImage_options_(image, {})
    handler.performRequests_error_([request], None)
    found = []
    for obs in request.results() or []:
        best = obs.topCandidates_(1)[0]
        b = obs.boundingBox()
        x, y, w, h = to_pixels((b.origin.x, b.origin.y, b.size.width, b.size.height), width, height)
        found.append((str(best.string()), float(best.confidence()), (x + ox, y + oy, w, h)))
    return found


def load_image(path: Path):
    url = NSURL.fileURLWithPath_(str(path))
    source = Quartz.CGImageSourceCreateWithURL(url, None)
    image = source and Quartz.CGImageSourceCreateImageAtIndex(source, 0, None)
    if image is None:
        raise ValueError(f"Can't open {path}")
    return image


def read_image(path: Path) -> tuple[list[tuple], int, int]:
    image = load_image(path)
    return (read_cgimage(image), Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image))


def warm_up():
    """Vision takes most of a second to load the first time; do that before it's needed."""
    ctx = Quartz.CGBitmapContextCreate(None, 64, 32, 8, 0, Quartz.CGColorSpaceCreateDeviceRGB(),
                                       Quartz.kCGImageAlphaPremultipliedLast)
    read_cgimage(Quartz.CGBitmapContextCreateImage(ctx))


def capture(window_id: int, path: Path) -> bool:
    """A picture of one window only (-o: without its shadow, -x: silently)."""
    r = subprocess.run(["/usr/sbin/screencapture", "-x", "-o", f"-l{window_id}", str(path)],
                       capture_output=True, timeout=10)
    return r.returncode == 0 and path.exists()


class Frame:
    """One picture of the dialog: its text, its pixels, and where things are in it.
    `pixel(x, y)` gives (r, g, b) 0-255; `scale` is picture pixels per screen point."""

    def __init__(self, found, width, height, pixel, scale, headers=None):
        self.found, self.width, self.height = found, width, height
        self.pixel, self.scale = pixel, scale
        # headers: known from an earlier picture (they don't move), for one whose text isn't read
        self.source, self.dest = headers or (self._header("Source Track"),
                                             self._header("Destination Track"))

    def _header(self, title):
        for text, _, (x, y, _, h) in self.found:
            if match_key(text) == match_key(title):
                return x, y + h / 2
        raise Stop(f'Can\'t see the "{title}" column in the dialog.')

    def _at(self, header, dx, dy):
        return header[0] + dx * self.scale, header[1] + dy * self.scale

    @property
    def search_box(self):
        return self._at(self.source, SEARCH_DX, SEARCH_DY)

    @property
    def clear_button(self):
        return self._at(self.dest, CLEAR_DX, SEARCH_DY)

    @property
    def list_top(self):
        return self.source[1] + LIST_DY * self.scale

    @property
    def list_bottom(self):
        return self.height - LIST_BOTTOM * self.scale

    @property
    def list_middle(self):
        return self.source[0] + SEARCH_DX * self.scale, (self.list_top + self.list_bottom) / 2

    def search_text(self) -> str:
        y0, s = self.search_box[1], self.scale
        words = []
        for t, _, (x, y, _, h) in self.found:
            if abs(y + h / 2 - y0) < 9 * s and self.source[0] - 5 * s < x < self.dest[0]:
                if x < self.source[0] + 15 * s:          # starts on the magnifying glass
                    t = re.sub(r"^\S(\s+|$)", "", t)     # read as O, Q, D …
                words.append(t)
        return " ".join(w for w in words if w)

    def search_focused(self) -> bool:
        """The box has a blue outline while it takes typing."""
        x, y0 = self.search_box
        for dy in range(int(-14 * self.scale), int(14 * self.scale) + 1):
            r, g, b = self.pixel(int(x + 60 * self.scale), int(y0 + dy))
            if b > 100 and b - r > 50:
                return True
        return False

    def rows(self) -> list[dict]:
        """The fully visible rows of the track list: {text, y}."""
        s = self.scale
        left, right = self.source[0] + 20 * s, self.dest[0] - 10 * s
        items = [f for f in self.found
                 if left < f[2][0] < right
                 and self.list_top + 4 * s < f[2][1] + f[2][3] / 2 < self.list_bottom - 4 * s]
        out = []
        for row in lines(items):
            named = [f for f in row if not _JUNK.match(f[0].strip())] or row
            out.append({"text": re.sub(r"\s*\W?New Track.*$", "", " ".join(f[0] for f in row)),
                        "y": row[0][2][1] + row[0][2][3] / 2,
                        "x": named[0][2][0]})           # where the name starts (indent)
        return out

    def icon(self, row) -> str | None:
        """"audio" or "midi" from the track icon left of the name, None if it can't tell.
        The MIDI keyboard fills about 75% of its box, the audio waveform about 40%
        (measured on a Cubase 15 Import Options screenshot, 2026-12-02)."""
        s, y0 = self.scale, row["y"]
        pts = [(x, y) for x in range(int(row["x"] - 45 * s), int(row["x"] - 6 * s))
               for y in range(int(y0 - 8 * s), int(y0 + 8 * s) + 1)
               if min(self.pixel(x, y)) > 150]
        if not pts:
            return None
        xs, ys = [p[0] for p in pts], [p[1] for p in pts]
        w, h = max(xs) - min(xs) + 1, max(ys) - min(ys) + 1
        if not (6 * s <= w <= 16 * s and 6 * s <= h <= 14 * s):
            return None
        fill = len(pts) / (w * h)
        return "midi" if fill > 0.6 else "audio" if fill < 0.5 else None

    def checkbox(self, y) -> tuple[float, float]:
        return self.source[0] + CHECK_DX * self.scale, y

    def _bright(self, cx, cy, half_x, half_y) -> list[tuple[int, int]]:
        hx, hy = int(half_x * self.scale), int(half_y * self.scale)
        return [(x, y) for x in range(int(cx) - hx, int(cx) + hx + 1)
                for y in range(int(cy) - hy, int(cy) + hy + 1)
                if min(self.pixel(x, y)) > 120]

    def checked(self, y) -> bool | None:
        """Ticked or not; None if there's no checkbox there. The box is found by its outline,
        since a row's text doesn't sit at exactly the box's height."""
        cx, _ = self.checkbox(y)
        edge = self._bright(cx, y, 9, 10)
        if not edge:
            return None
        xs, ys = [p[0] for p in edge], [p[1] for p in edge]
        for side in (max(xs) - min(xs), max(ys) - min(ys)):
            if not 9 * self.scale <= side <= 16 * self.scale:
                return None
        mx, my = (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2
        return len(self._bright(mx, my, 3.5, 3.5)) > 3 * self.scale      # tick strokes

    def scrolls(self) -> bool:
        """Is there a scrollbar, i.e. rows out of sight?"""
        x = int(self.dest[0] + SCROLLBAR_DX * self.scale)
        run = 0
        for y in range(int(self.list_top), int(self.list_bottom)):
            run = run + 1 if min(self.pixel(x, y)) > 200 else 0
            if run >= 8 * self.scale:                      # the thumb
                return True
        return False


# ── choosing the row ──────────────────────────────────────────────────────

# what icons and the colour bar get read as, in front of a name
_JUNK = re.compile(r"^(\W+|I|l|FX|it\w{1,2})$")


def without_icon(text: str) -> str:
    words = text.split()
    while len(words) > 1 and _JUNK.match(words[0]):
        words.pop(0)
    text = " ".join(words)
    return text.lstrip("|•· ")


def matching(rows: list[dict], name: str) -> list[int]:
    """Rows reading as `name`; only if none does, rows that do once icon junk is dropped."""
    want = match_key(name)
    exact = [i for i, r in enumerate(rows) if match_key(r["text"]) == want]
    junk = [i for i, r in enumerate(rows)
            if i not in exact and match_key(without_icon(r["text"])) == want]
    return exact + junk


def folder_of(rows: list[dict], i: int, scale: float) -> str:
    """The folder row a search result row sits in: the nearest row above it that's indented less."""
    for j in range(i - 1, -1, -1):
        if rows[j].get("x", 0) < rows[i].get("x", 0) - 5 * scale:
            return without_icon(rows[j]["text"]).upper()
    return ""


def pick(rows: list[dict], hits: list[int], hint: dict | None, icon, scale: float) -> list[int]:
    """The rows among same-named `hits` that `hint` (tracks_with_data.select_hint) points to:
    one when something settles it, else all of those still in question (all are ticked)."""
    hint = hint or {}
    if hint.get("of", 1) == len(hits) and hint.get("nth", 0) < len(hits):
        return [hits[hint["nth"]]]           # every row of that name was in the export: by order
    c = list(hits)
    if hint.get("kind"):
        kinds = [icon(rows[i]) for i in c]
        if None not in kinds and hint["kind"] in kinds:
            c = [i for i, k in zip(c, kinds) if k == hint["kind"]]
    if len(c) > 1 and hint.get("folder"):
        inside = [i for i in c if folder_of(rows, i, scale).startswith(hint["folder"])]
        if inside:
            c = inside
    return c


def stitch(seen: list[dict], page: list[dict]) -> list[dict]:
    """Add the next scrolled page to the rows seen so far, dropping the overlap."""
    a = [match_key(r["text"]) for r in seen]
    b = [match_key(r["text"]) for r in page]
    for k in range(min(len(a), len(b)), 0, -1):
        if a[-k:] == b[:k]:
            return seen + page[k:]
    raise Skip("couldn't follow the list while scrolling")


# ── doing it ──────────────────────────────────────────────────────────────

def _to_top(ui, f) -> Frame:
    ui.scroll(f.list_middle, 100_000)
    return ui.look()


def _page_down(ui, f) -> Frame:
    ui.scroll(f.list_middle, -int((f.list_bottom - f.list_top) / f.scale / 2))
    return ui.look()


def _find_rows(ui, f: Frame, name: str, hint: dict | None = None) -> tuple[Frame, list[dict] | None]:
    """The rows to tick for `name` in the search result: (frame, rows), or (frame, None) when
    the result is too long to see at once and has several rows of that name: then every one of
    them is ticked while scrolling (_tick_every). A single row is scrolled into view."""
    long = f.scrolls()
    if long:
        f = _to_top(ui, f)
        rows = f.rows()
        for _ in range(200):
            f = _page_down(ui, f)
            more = stitch(rows, f.rows())
            if len(more) == len(rows):
                break
            rows = more
        else:
            raise Skip("the search result is too long to check")
    else:
        rows = f.rows()
        if not matching(rows, name):
            f = ui.look(wait=0.4)            # in case the list hadn't caught up
            rows = f.rows()
    hits = matching(rows, name)
    if not hits:
        raise Skip("not found")
    if len(hits) > 1:
        if long:
            return f, None
        if not hint:
            return f, [rows[i] for i in hits]
        return f, [rows[i] for i in pick(rows, hits, hint, lambda r: f.icon(r), f.scale)]
    if long:
        f = _to_top(ui, f)
        for _ in range(200):
            if matching(f.rows(), name):
                break
            f = _page_down(ui, f)
    now = f.rows()
    hit = matching(now, name)
    if len(hit) != 1:
        raise Skip("lost it while scrolling")
    return f, [now[hit[0]]]


def _tick_every(ui, f: Frame, name: str) -> int:
    """Tick every row called `name` in a result too long to see at once, page by page.
    Returns how many rows of that name it saw."""
    f = _to_top(ui, f)
    seen = []
    for _ in range(200):
        page = f.rows()
        for i in matching(page, name):
            if f.checked(page[i]["y"]) is False:
                _tick_row(ui, f, page[i], name)
                f = ui.glance()
        more = stitch(seen, page) if seen else page
        if seen and len(more) == len(seen):
            break
        seen = more
        f = _page_down(ui, f)
    return len(matching(seen, name))


def _fold(text: str) -> str:
    return match_key(text).replace("q", "o")             # 0 can read as O or Q


def _reads_as(f: Frame, query: str) -> bool:
    """Does the search box hold `query`? (The cursor can read as "l".)"""
    return _fold(f.search_text()) in (_fold(query), _fold(query) + "l")


def _all_but_the_end(f: Frame, query: str) -> bool:
    """The same, allowing for the last character: the text cursor stands against it and can
    turn it into another one ("H910|" has been read as "H919")."""
    read, want = _fold(f.search_text()), _fold(query)
    return len(want) >= 4 and read[:len(want) - 1] == want[:-1] and len(read) <= len(want) + 1


def _search(ui, query: str) -> Frame:
    if getattr(ui, "searched", None) == query:        # already showing: don't type it again
        f = ui.look()
        if _reads_as(f, query):
            return f
    f = ui.glance()
    ui.click(f.clear_button)          # empties the box (or just focuses it if already empty)
    f = ui.glance()
    if not f.search_focused():
        ui.click(f.search_box)
        f = ui.glance()
    if not f.search_focused():
        raise Stop("The search box didn't take the cursor, so nothing was typed.")
    ui.type(query)
    f = ui.look()
    for wait in (0.4, 0.3):              # look again: the cursor blinks
        if _reads_as(f, query):
            break
        f = ui.look(wait=wait)
    if not (_reads_as(f, query) or _all_but_the_end(f, query)):
        raise Stop(f'Typed "{query}" but the search box reads "{f.search_text()}".')
    ui.searched = query
    return f


def _tick_row(ui, f: Frame, row: dict, name: str) -> str:
    state = f.checked(row["y"])
    if state is None:
        raise Skip("no checkbox beside it")
    if state:
        return "already ticked"
    ui.click(f.checkbox(row["y"]))
    if not ui.glance().checked(row["y"]) and not ui.glance(wait=0.4).checked(row["y"]):
        raise Stop(f'Clicked the box for "{name}" but it doesn\'t show as ticked. Check the dialog.')
    return "ticked"


def groups(names: list[str]) -> list[tuple[str, list[str]]]:
    """(search text, names) with neighbours that start with the same words sharing a search."""
    out = []
    for name in names:
        if out:
            query, members = out[-1]
            common = []
            for a, b in zip(query.split(" "), name.split(" ")):
                if a != b:
                    break
                common.append(a)
            shared = " ".join(common)
            if len(shared) >= 4:
                out[-1] = (shared, members + [name])
                continue
        out.append((name, [name]))
    return out


def _sweep(ui, f: Frame, query: str, pending: list[str], done):
    """Deal with every wanted track this search result already settles, so none of them is
    searched for again:
      - one that shows as ticked (ticked tracks stay listed in later searches);
      - one whose name contains the search text, when the whole result is in view: every row
        with that name is then on screen, so seeing it once means there is only one."""
    if not ui.unchanged(f):
        return
    complete = not f.scrolls()
    rows = f.rows()
    for name in list(pending):
        hit = matching(rows, name)
        if len(hit) != 1:
            continue
        state = f.checked(rows[hit[0]]["y"])
        if state:
            done(name)
        elif state is False and complete and query.lower() in name.lower():
            _tick_row(ui, f, rows[hit[0]], name)
            done(name)


def select(ui, names: list[str], progress=lambda i, n, name: None,
           note=lambda text: None, hints: dict | None = None) -> dict:
    """Tick every name. Returns {done: [names], skipped: [(name, why)], stopped: why | ""}."""
    out = {"done": [], "skipped": [], "stopped": ""}
    pending = list(dict.fromkeys(names))
    total = len(pending)

    def done(name):
        pending.remove(name)
        out["done"].append(name)
        progress(total - len(pending), total, name)

    def again(step):
        """step(), redone from scratch after a pause (the search box is typed again)."""
        def fresh():
            ui.searched = None
            return step()
        try:
            return step()
        except front.Resumed:
            return front.retry(fresh, Stop)

    def search(query):
        def step():
            f = _search(ui, query)
            note(f'searched "{query}"')
            _sweep(ui, f, query, pending, done)
            return f
        return again(step)

    def one(name):
        """Search for one track and tick it, unless that search's sweep already did."""
        f = search(name)
        if name not in pending:
            return
        hint = (hints or {}).get(name)
        f, rows = _find_rows(ui, f, name, hint)
        if not ui.unchanged(f):                  # the list moved since it was read: read again
            f, rows = _find_rows(ui, ui.look(wait=0.3), name, hint)
        if rows is None:
            n = _tick_every(ui, f, name)
            note(f'"{name}": ticked all {n} rows of that name')
        else:
            for row in rows:
                _tick_row(ui, f, row, name)
            if len(rows) > 1:
                note(f'"{name}": ticked all {len(rows)} rows of that name')
        done(name)

    try:
        for query, members in groups(list(pending)):
            members = [m for m in members if m in pending]
            if not members:
                continue
            progress(total - len(pending) + 1, total, members[0])
            if len(members) > 1:
                search(query)
            for name in members:
                if name in pending:
                    try:
                        again(lambda: one(name) if name in pending else None)
                    except Skip as e:
                        pending.remove(name)
                        out["skipped"].append((name, str(e)))
        try:
            ui.click(ui.glance().clear_button)  # leave the full list showing
        except front.Resumed:
            pass
        ui.searched = None
    except Stop as e:
        out["stopped"] = str(e)
    except Exception as e:
        out["stopped"] = f"Something went wrong: {e}"
    return out


class Cubase:
    """The real dialog: pictures of its window, and mouse and keyboard events."""

    def __init__(self):
        if not Quartz.CGPreflightScreenCaptureAccess():
            Quartz.CGRequestScreenCaptureAccess()
            raise Stop("DS Monitor needs Screen Recording (System Settings › Privacy & Security), "
                       "then a restart.")
        if not Quartz.CGPreflightPostEventAccess():
            Quartz.CGRequestPostEventAccess()
            raise Stop("DS Monitor needs Accessibility (System Settings › Privacy & Security).")
        self.mouse = None             # where this run last put the pointer
        self.headers = None           # where the column headers are, once read
        self.scale = 2.0
        self.start = self._pointer()
        self.tmp = tempfile.TemporaryDirectory()
        self._window()
        self._activate()

    def _window(self) -> dict:
        w = find_dialog(Quartz.CGWindowListCopyWindowInfo(
            Quartz.kCGWindowListOptionOnScreenOnly, Quartz.kCGNullWindowID) or [])
        if w is None:
            raise Stop("Open Cubase's Import Tracks from Project first (or it was closed).")
        return w

    def _activate(self):
        if front.bring_to_front(self._window()["kCGWindowOwnerPID"]):
            return
        raise Stop("Couldn't bring Cubase to the front. Click the dialog, then try again.")

    @staticmethod
    def _front():
        # asked of the window server: NSWorkspace's answer goes stale off the main thread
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
        # the mouse moved: pause until it rests, then Resumed (the step is redone)
        front.check_mouse(self, self._pointer, Stop)
        w = self._window()
        front.keep_front(self, w["kCGWindowOwnerPID"], Stop)      # brings Cubase back if it slipped
        return w

    def _grab(self):
        """A picture of the dialog's window. In-process takes ~25 ms; the screencapture tool
        (~350 ms) is there in case macOS stops allowing that."""
        w = self.guard()
        image = Quartz.CGWindowListCreateImage(
            Quartz.CGRectNull, Quartz.kCGWindowListOptionIncludingWindow, w["kCGWindowNumber"],
            Quartz.kCGWindowImageBoundsIgnoreFraming)
        if image is None:
            path = Path(self.tmp.name) / "dialog.png"
            path.unlink(missing_ok=True)
            if not capture(w["kCGWindowNumber"], path):
                raise Stop("Couldn't take a picture of the dialog.")
            image = load_image(path)
        self.scale = Quartz.CGImageGetWidth(image) / w["kCGWindowBounds"]["Width"]
        return image

    def _column(self, image):
        """The part of the picture with the search box and the track list."""
        if not self.headers:
            return None
        (sx, sy), (dx, _), s = *self.headers, self.scale
        top = sy + (SEARCH_DY - 20) * s
        left = max(0, sx - 25 * s)
        return (left, top, dx + (SCROLLBAR_DX + 8) * s - left,
                Quartz.CGImageGetHeight(image) - top)

    def _list_bytes(self, image) -> bytes:
        """The track list's pixels (not the search box: its cursor blinks). Sliced out of the
        whole picture's bytes: a cropped CGImage still hands back all of them."""
        data = memoryview(Quartz.CGDataProviderCopyData(Quartz.CGImageGetDataProvider(image)))
        if not self.headers:
            return data.tobytes()
        row, bpp = Quartz.CGImageGetBytesPerRow(image), Quartz.CGImageGetBitsPerPixel(image) // 8
        x, _, w, _ = self._column(image)
        top = int(self.headers[0][1] + LIST_DY * self.scale)
        bottom = int(Quartz.CGImageGetHeight(image) - LIST_BOTTOM * self.scale)
        a = int(x) * bpp
        b = min(int(x + w), Quartz.CGImageGetWidth(image)) * bpp
        return b"".join(data[y * row + a:y * row + b] for y in range(top, bottom, 3))

    def _settled(self, wait):
        """A picture once the list has stopped changing."""
        time.sleep(wait)
        image = self._grab()
        before = self._list_bytes(image)
        for _ in range(40):
            time.sleep(0.06)
            image = self._grab()
            now = self._list_bytes(image)
            if now == before:
                break
            before = now
        return image

    def _frame(self, image, found) -> Frame:
        rep = AppKit.NSBitmapImageRep.alloc().initWithCGImage_(image)
        f = Frame(found, Quartz.CGImageGetWidth(image), Quartz.CGImageGetHeight(image),
                  pixel_reader(rep), self.scale, headers=None if found else self.headers)
        f.signature = self._list_bytes(image)
        return f

    def look(self, wait=0.05) -> Frame:
        """The dialog with its text read."""
        image = self._settled(wait)
        found = read_cgimage(image, self._column(image))
        f = self._frame(image, found)
        if not self.headers:
            self.headers = f.source, f.dest
            f.signature = self._list_bytes(image)
        return f

    def glance(self, wait=0.02) -> Frame:
        """The dialog's pixels only (no text), which is all a cursor or checkbox check needs."""
        if not self.headers:
            return self.look(wait)
        return self._frame(self._settled(wait), [])

    def unchanged(self, f) -> bool:
        return self._list_bytes(self._grab()) == f.signature

    def _screen_point(self, point):
        b = self.guard()["kCGWindowBounds"]
        return b["X"] + point[0] / self.scale, b["Y"] + point[1] / self.scale

    def _post(self, event):
        Quartz.CGEventPost(Quartz.kCGHIDEventTap, event)

    def _move(self, p):
        self._post(Quartz.CGEventCreateMouseEvent(None, Quartz.kCGEventMouseMoved, p, 0))
        self.mouse = p
        time.sleep(0.02)

    def click(self, point):
        p = self._screen_point(point)
        self._move(p)
        self.guard()
        for kind in (Quartz.kCGEventLeftMouseDown, Quartz.kCGEventLeftMouseUp):
            event = Quartz.CGEventCreateMouseEvent(None, kind, p, Quartz.kCGMouseButtonLeft)
            Quartz.CGEventSetFlags(event, 0)
            self._post(event)
            time.sleep(0.025)
        time.sleep(0.03)

    def type(self, text):
        for ch in text:
            if ch in "\r\n\t\x1b":
                continue                       # never Return, Tab or Esc
            self.guard()
            for down in (True, False):
                event = Quartz.CGEventCreateKeyboardEvent(None, 0, down)
                Quartz.CGEventSetFlags(event, 0)
                Quartz.CGEventKeyboardSetUnicodeString(event, len(ch.encode("utf-16-le")) // 2, ch)
                self._post(event)
            time.sleep(0.008)
        time.sleep(0.12)                       # let the list filter before it's looked at

    def scroll(self, point, points):
        """Positive: towards the top."""
        self._move(self._screen_point(point))
        self.guard()
        step = 100_000 if points > 0 else points      # pixels
        self._post(Quartz.CGEventCreateScrollWheelEvent(
            None, Quartz.kCGScrollEventUnitPixel, 1, step))
        time.sleep(0.08)

    def close(self):
        if self.mouse is not None:
            x, y = self._pointer()
            if abs(x - self.mouse[0]) <= 12 and abs(y - self.mouse[1]) <= 12:
                Quartz.CGWarpMouseCursorPosition(self.start)
        self.tmp.cleanup()


def pixel_reader(rep):
    """pixel(x, y) -> (r, g, b) for an NSBitmapImageRep, from the top-left; black outside it."""
    width, height = rep.pixelsWide(), rep.pixelsHigh()

    def pixel(x, y):
        if not (0 <= x < width and 0 <= y < height):
            return 0, 0, 0
        c = rep.colorAtX_y_(x, y)
        return (round(c.redComponent() * 255), round(c.greenComponent() * 255),
                round(c.blueComponent() * 255))

    return pixel


def run(names: list[str], progress=lambda i, n, name: None,
        note=lambda text: None, hints: dict | None = None) -> dict:
    """select() on the real dialog."""
    try:
        ui = Cubase()
    except Stop as e:
        return {"done": [], "skipped": [], "stopped": str(e)}
    try:
        return select(ui, names, progress, note, hints)
    finally:
        ui.close()
