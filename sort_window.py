"""The Sort into Folders panel: the loose tracks of the open project under the folders they'd
go to, all ticked. Untick what should stay (click, drag, shift-click, a heading for its
folder, or the keys of the Tracks with Data panel), then Sort. Tracks with no folder are
listed at the end, without a box. "In use | Everything" at the top: only enabled tracks
that hold MIDI or audio (how it always opens), or the empty and disabled ones too.
Main thread only, except the sorting itself.
"""

import threading
import time
from pathlib import Path

import objc
from AppKit import NSButton, NSColor, NSMakeRect, NSScrollView, NSSegmentedControl, NSView
from Foundation import NSObject
from PyObjCTools.AppHelper import callAfter

import data_window as dw
from folder_plan import in_use, to_sort, unused
from pick_model import Picker

WIDTH = 520
SHOW_W = 230                # the In use | Everything switch
_open = []
_done: dict = {}            # (path, mtime) of a save → "at" of the tracks sorted since it
log = lambda msg: None      # monitor.py sets this to its log()


def groups(moves: list[dict], everything=True) -> list[tuple[tuple | None, list[int]]]:
    """(folder path, indexes into moves) per folder, in the order folders first appear;
    the tracks with no folder last, under None. everything=False: only tracks in use."""
    out: dict = {}
    for i, m in enumerate(moves):
        if not everything and not in_use(m):
            continue
        out.setdefault(m["dest"], []).append(i)
    stay = out.pop(None, None)
    return list(out.items()) + ([(None, stay)] if stay else [])


def chosen_moves(moves: list[dict], ticked: set[int]) -> list[dict]:
    """The plan with unticked tracks kept in place but sent nowhere, so tracks that share a
    name still line up with the rows on screen."""
    return [m if i in ticked or not m["dest"] else dict(m, dest=None, why="unticked")
            for i, m in enumerate(moves)]


def without(moves: list[dict], off: set[int], moved: set[int]) -> tuple[list[dict], set[int]]:
    """The plan and its unticked indexes once the moved tracks are out of it."""
    keep = [i for i in range(len(moves)) if i not in moved]
    return [moves[i] for i in keep], {k for k, i in enumerate(keep) if i in off}


def subtitle(moves: list[dict], everything: bool, done=0) -> str:
    """The line under the cue's name, after when it was saved. done: tracks sorted since."""
    n, both = len(to_sort(moves, everything)), len(to_sort(moves, True))
    if n:
        return "untick what should stay"
    if both:
        return f"no {'more tracks' if done else 'track'} in use to sort, {both} unused under Everything"
    if done:
        return "everything is sorted"
    return "no loose tracks with a folder to go to"


class _SortController(NSObject):
    def initWithMoves_(self, moves):
        self = objc.super(_SortController, self).init()
        if self is None:
            return None
        self.moves = moves
        self.everything = False         # the switch: unused tracks listed too
        self.off = set()                # moves unticked by hand, kept when the switch is flipped
        self.save = None                # (path, mtime) of the save the list is from
        self.show = None                # the switch itself
        self.index = []                 # moves index per tickable row
        self.boxes, self.labels, self.tops, self.heads, self.sections = [], [], [], [], []
        self.picker = Picker(0)
        self.highlight = self.view = self.button = self.status = self.panel = None
        self.running = False
        self.cpr = None
        self.dirty = 0                  # outputs fixed since the save: Rescan saves first
        self.again = None
        return self

    @objc.python_method
    def outputs_changed(self, n):
        """Fix Outputs changed n outputs in Cubase: the list is from the save before, so the
        Rescan button saves first (Save & Rescan)."""
        self.dirty = n
        self.again.setTitle_("Save & Rescan")
        self.status.setTextColor_(NSColor.systemOrangeColor())
        self.status.setStringValue_(f"{n} output{'s' if n != 1 else ''} fixed since the last save: "
                                    "Save & Rescan to sort them too")

    def switchTracks_(self, sender):
        """In use | Everything: the same plan, listed again."""
        if self.running:
            sender.setSelectedSegment_(int(self.everything))
            return
        # after this click: the tab is rebuilt
        callAfter(show, self.cpr, self.moves, True, sender.selectedSegment() == 1, self.unticked(),
                  self.dirty)

    @objc.python_method
    def unticked(self):
        off = set(self.off)
        for k, on in enumerate(self.picker.on):
            (off.discard if on else off.add)(self.index[k])
        return off

    # the list's mouse and keys: the same as the Tracks with Data panel
    @objc.python_method
    def refresh(self, follow=False):
        _refresh(self, follow)

    @objc.python_method
    def _count(self):
        n = sum(self.picker.on)
        self.button.setTitle_(f"Sort {n}" if n else "Sort")
        self.button.setEnabled_(bool(n) and not self.running)

    @objc.python_method
    def row_at(self, y):
        import bisect
        return max(0, bisect.bisect_right(self.tops, y) - 1)

    @objc.python_method
    def mouse_down(self, y, shift):
        if self.running:
            return
        self.dragging = False
        for k, top in enumerate(self.heads):
            if top <= y < top + 22:
                self.picker.section(*self.sections[k])
                break
        else:
            if not self.tops:
                return
            i = self.row_at(y)
            if not (self.tops[i] <= y < self.tops[i] + dw.ROW):
                return
            self.picker.press(i, shift)
            self.dragging = True
        self.refresh()

    @objc.python_method
    def mouse_dragged(self, y):
        if self.dragging and not self.running:
            self.picker.drag(self.row_at(y))
            self.refresh()

    @objc.python_method
    def key_down(self, code, shift, command, page):
        if self.running:
            return False
        return _keys(self, code, shift, command, page)

    def sort_(self, sender):
        if self.running:                            # it's the Stop button while paused
            import front
            front.cancel.set()
            sender.setEnabled_(False)
            self.status.setStringValue_("Stopping…")
            return
        ticked = {self.index[k] for k, on in enumerate(self.picker.on) if on}
        if not ticked:
            return
        moves = chosen_moves(self.moves, ticked)
        self.running = True
        self.show.setEnabled_(False)
        self._run_title = str(sender.title())
        sender.setEnabled_(False)
        import front
        import organise_window
        organise_window.select(organise_window.SORT)
        front.start_run(lambda on: callAfter(self.paused, on))
        for label in self.labels:
            label.setTextColor_(NSColor.labelColor())
            label.setToolTip_(None)
        self.status.setTextColor_(NSColor.secondaryLabelColor())
        self.status.setStringValue_("Sorting… move the mouse to pause")
        self.panel.setIgnoresMouseEvents_(True)     # clicks pass through to Cubase
        dw._hand_to_cubase()

        def work():
            try:
                import folder_sort
                t = time.time()
                r = folder_sort.run(self.cpr, moves=moves, note=lambda s: log(f"[sort] {s}"))
                r["secs"] = time.time() - t
            except Exception as e:
                r = {"moved": [], "left": [], "stopped": f"Couldn't sort: {e}", "secs": 0}
            callAfter(self.finished, r)

        threading.Thread(target=work, daemon=True).start()


    @objc.python_method
    def paused(self, on):
        """front's pause (the mouse moved): the panel takes clicks again and its button is Stop;
        when the mouse rests, clicks pass through to Cubase again."""
        if not self.running:
            return
        self.panel.setIgnoresMouseEvents_(not on)
        self.button.setTitle_("Stop" if on else self._run_title)
        self.button.setEnabled_(on)
        self.status.setStringValue_("Paused: keep the mouse still to go on, or press Stop" if on
                                    else "Going on… move the mouse to pause")

    @objc.python_method
    def finished(self, r):
        import front
        front.end_run()
        self.running = False
        self.show.setEnabled_(True)
        self.panel.setIgnoresMouseEvents_(False)
        meant = {self.moves[i]["name"] for k, i in enumerate(self.index) if self.picker.on[k]}
        left = {n: why for n, why in r["left"] if n in meant and why != "unticked"}
        moved = set(r["moved"])
        # the moved tracks leave the list: the saved file still has them where they were, so
        # they'd be offered (and sorted) again until the next save
        done = {self.moves[i]["at"] for k, i in enumerate(self.index)
                if self.picker.on[k] and self.moves[i]["name"] in moved and self.moves[i]["name"] not in left}
        if done:
            _done.setdefault(self.save, set()).update(done)
            show(self.cpr, self.moves, True, self.everything, self.unticked(), self.dirty)
            self = _open[0][1]              # the tab was rebuilt
        for k, i in enumerate(self.index):
            name = self.moves[i]["name"]
            if name in left:
                self.labels[k].setTextColor_(NSColor.systemOrangeColor())
                self.labels[k].setToolTip_(left[name])
        text = f"Moved {len(r['moved'])} in {r.get('secs', 0):.0f} s"
        if left:
            text += f" · {len(left)} not (orange)"
        if r["stopped"]:
            text = f"Stopped, {text}. {r['stopped']}"
        self.status.setTextColor_(NSColor.systemOrangeColor() if r["stopped"] or left
                                  else NSColor.secondaryLabelColor())
        self.status.setStringValue_(text + (f" · {UNSAVED}" if done and not r["stopped"] else ""))
        self.status.setToolTip_("\n".join([text] + [f"{n}: {w}" for n, w in left.items()]))
        log(f"[sort] {text}" + "".join(f"; {n}: {w}" for n, w in left.items()))
        self._count()

    def rescan_(self, sender):
        """Read the saved file again and rebuild the list. After Fix Outputs (dirty): save in
        Cubase first, with its own Save command over the DS Commands remote (no keystroke),
        wait for the file to change, then read it, and check the routing again."""
        if self.running:
            return
        if not self.dirty:
            self._rescan()
            return
        self.running = True
        sender.setEnabled_(False)
        self.status.setTextColor_(NSColor.secondaryLabelColor())
        self.status.setStringValue_("Saving in Cubase…")

        def work():
            ok = save_and_wait(self.cpr)
            callAfter(self._saved, ok)

        threading.Thread(target=work, daemon=True).start()

    @objc.python_method
    def _saved(self, ok):
        self.running = False
        self.again.setEnabled_(True)
        if ok is not True:
            self.status.setTextColor_(NSColor.systemOrangeColor())
            self.status.setStringValue_(ok)
            self.status.setToolTip_(ok)
            log(f"[sort] save & rescan: {ok}")
            return
        log(f"[sort] saved {self.cpr.name} from the panel")
        self._rescan(recheck=True)

    @objc.python_method
    def _rescan(self, recheck=False):
        import folder_plan
        cpr = open_cpr(self.cpr)
        if cpr != self.cpr:
            log(f"[sort] {cpr.stem} is open now, not {self.cpr.stem}")
            recheck = True                 # the Routing tab follows it too
        try:
            moves = folder_plan.plan_for(cpr)
        except Exception as e:
            self.status.setTextColor_(NSColor.systemOrangeColor())
            self.status.setStringValue_(f"Couldn't read {cpr.name}: {e}")
            return
        log(f"[sort] rescan {cpr.name}: {folder_plan.summary(moves)}")
        callAfter(show, cpr, moves, True, self.everything)        # after this click: the tab is rebuilt
        if recheck:
            import organise_window
            again = organise_window._state.get("recheck")
            if again:                      # the Routing tab follows the new save too
                callAfter(again)


def open_cpr(shown: Path) -> Path:
    """The saved project to rescan: the one open in Cubase, else the one shown."""
    try:
        import folder_sort
        name = folder_sort.open_project_name()
        return (folder_sort.find_cpr(name, shown) if name else None) or shown
    except Exception as e:
        log(f"[sort] couldn't ask Cubase which project is open: {e}")
        return shown


SAVE_WAIT = 10.0


def save_and_wait(cpr: Path, wait=SAVE_WAIT) -> bool | str:
    """Cubase's Save (CC 6 on the DS Commands remote), then until `cpr` is written and stays
    the same size for a moment. True, or what went wrong (to show)."""
    import cubase_commands
    try:
        before = cpr.stat().st_mtime_ns
    except OSError:
        before = None
    try:
        cmd = cubase_commands.Commands()
        try:
            cmd.run(cubase_commands.SAVE, wait=0)
        finally:
            cmd.close()
    except Exception as e:
        return f"Couldn't send Save to Cubase ({e}). Save by hand, then Rescan."
    end, size = time.time() + wait, None
    while time.time() < end:
        time.sleep(0.25)
        try:
            st = cpr.stat()
        except OSError:
            continue                       # Cubase replaces the file: gone for a moment
        if st.st_mtime_ns != before:
            if size == st.st_size:
                return True
            size = st.st_size
    return ("Cubase didn't save. Import the Generic Remote file again (it now has Save on CC 6: "
            "python3 cubase_commands.py), or save by hand, then Rescan.")


def _refresh(ctl, follow=False):
    for box, on in zip(ctl.boxes, ctl.picker.on):
        if bool(box.state()) != on:
            box.setState_(1 if on else 0)
    i = ctl.picker.cursor
    ctl.highlight.setHidden_(i is None)
    if i is not None:
        frame = ctl.highlight.frame()
        frame.origin.y = ctl.tops[i]
        ctl.highlight.setFrame_(frame)
        if follow:
            ctl.view.scrollRectToVisible_(NSMakeRect(0, ctl.tops[i] - dw.HEADING, 1,
                                                     dw.ROW + dw.HEADING))
    ctl._count()


def _keys(ctl, code, shift, command, page):
    p, everything = ctl.picker, len(ctl.index)
    step = {dw.KEY_UP: -everything if command else -1, dw.KEY_DOWN: everything if command else 1,
            dw.KEY_PAGE_UP: -page, dw.KEY_PAGE_DOWN: page,
            dw.KEY_HOME: -everything, dw.KEY_END: everything}.get(code)
    if code == dw.KEY_A and command:
        p.set_all(not shift)
    elif step is not None:
        p.move(step, shift)
    elif code == dw.KEY_SPACE and not command:
        p.toggle()
    else:
        return False
    ctl.refresh(follow=code != dw.KEY_A)
    return True


def _list_view(moves, w, ctl):
    """Folder headings with their tracks, then the ones staying, top to bottom."""
    placed, y = [], 4
    for dest, idx in groups(moves, ctl.everything):
        y += dw.HEAD_GAP if placed else 0
        placed.append(("heading", dest, idx, y))
        y += dw.HEADING
        for i in idx:
            placed.append(("row", dest, i, y))
            y += dw.ROW
    doc = dw._TrackList.alloc().initWithFrame_(NSMakeRect(0, 0, w, y + 16))
    doc.setAutoresizingMask_(dw.NSViewWidthSizable)
    doc.ctl, ctl.view = ctl, doc
    cursor = NSView.alloc().initWithFrame_(NSMakeRect(dw.PAD - 6, 0, w - 2 * dw.PAD + 12, dw.ROW))
    cursor.setWantsLayer_(True)
    cursor.layer().setCornerRadius_(5)
    cursor.layer().setBackgroundColor_(NSColor.colorWithWhite_alpha_(0.5, 0.35).CGColor())
    cursor.setAutoresizingMask_(dw.NSViewWidthSizable)
    cursor.setHidden_(True)
    doc.addSubview_(cursor)
    ctl.highlight = cursor
    secondary, tertiary = NSColor.secondaryLabelColor(), NSColor.tertiaryLabelColor()
    for kind, dest, x, y in placed:
        if kind == "heading":
            title = " › ".join(dest) if dest else "Staying put (no folder)"
            if dest:
                ctl.sections.append((len(ctl.boxes), len(ctl.boxes) + len(x)))
                ctl.heads.append(y)
            line = NSView.alloc().initWithFrame_(NSMakeRect(dw.PAD, y + 21, w - 2 * dw.PAD, 1))
            line.setWantsLayer_(True)
            line.layer().setBackgroundColor_(NSColor.separatorColor().CGColor())
            line.setAutoresizingMask_(dw.NSViewWidthSizable)
            doc.addSubview_(line)
            h = dw._text(title.upper(), NSMakeRect(dw.PAD + 2, y + 3, w - 2 * dw.PAD - 44, 16),
                         size=11, weight=dw.NSFontWeightBold, color=secondary)
            h.setAutoresizingMask_(dw.NSViewWidthSizable)
            c = dw._text(str(len(x)), NSMakeRect(w - dw.PAD - 42, y + 3, 40, 16), size=11,
                         weight=dw.NSFontWeightBold, color=secondary, right=True)
            c.setAutoresizingMask_(dw.NSViewMinXMargin)
            doc.addSubview_(h)
            doc.addSubview_(c)
            continue
        m = moves[x]
        gw = 210
        if dest:
            box = NSButton.alloc().initWithFrame_(NSMakeRect(dw.PAD, y + 3, 18, 18))
            box.setButtonType_(dw.NSButtonTypeSwitch)
            box.setTitle_("")
            doc.addSubview_(box)
        name = dw._text(m["name"], NSMakeRect(dw.PAD + dw.BOX, y + 3, w - 2 * dw.PAD - dw.BOX - gw - 8, 18),
                        size=13, weight=dw.NSFontWeightMedium, color=None if dest else secondary)
        name.setAutoresizingMask_(dw.NSViewWidthSizable)
        text = f"{m['group']}  ·  from {m['src'][-1]}" if m.get("src") else (m["group"] or m["why"])
        if unused(m):
            text = f"{unused(m)}  ·  {text}"
        info = dw._text(text, NSMakeRect(w - dw.PAD - gw, y + 5, gw, 16), size=11,
                        color=tertiary, right=True)
        info.setAutoresizingMask_(dw.NSViewMinXMargin)
        info.setToolTip_(m["why"])
        doc.addSubview_(name)
        doc.addSubview_(info)
        if dest:
            ctl.tops.append(y)
            ctl.boxes.append(box)
            ctl.labels.append(name)
            ctl.index.append(x)
    ctl.picker = Picker(len(ctl.boxes))
    ctl.picker.on = [i not in ctl.off for i in ctl.index]
    return doc, y + 16


def close_all():
    import organise_window
    organise_window.close()


UNSAVED = "save in Cubase before you Rescan"


def show(cpr: Path, moves: list[dict], select=True, everything=False, off=(), dirty=False):
    """The Sort tab of the Routing and Sort panel (organise_window) for the open project's
    saved file `cpr` and its plan. everything: list the unused tracks too (it opens on the ones
    in use); off: moves (indexes) to leave unticked; dirty: outputs fixed since the save.
    Tracks sorted since that save are left out: the file still has them in their old place."""
    import organise_window as ow
    try:
        save = (str(cpr), cpr.stat().st_mtime_ns)
    except OSError:
        save = (str(cpr), None)
    sorted_ = _done.get(save, set())
    moved = {i for i, m in enumerate(moves) if m.get("at") in sorted_}
    moves, off = without(moves, set(off), moved)
    n = len(to_sort(moves, everything))
    doc_h = sum(dw.HEADING + dw.HEAD_GAP + dw.ROW * len(i) for _, i in groups(moves, everything)) + 20
    needed = dw.TOP + doc_h + 66
    _open.clear()
    panel, bg, w, h = ow.host(ow.SORT, cpr.stem, needed if moves else 200)
    ctl = _SortController.alloc().initWithMoves_(moves)
    ctl.cpr, ctl.everything, ctl.off, ctl.save = cpr, everything, set(off), save

    title = dw._text(cpr.stem, NSMakeRect(dw.PAD, h - 58, w - 2 * dw.PAD - SHOW_W - 8, 24), size=18,
                     weight=dw.NSFontWeightBold)
    title.setAutoresizingMask_(dw.NSViewWidthSizable | dw.NSViewMinYMargin)
    bg.addSubview_(title)
    try:
        age = (time.time() - cpr.stat().st_mtime) / 60
        saved = f"Saved {age:.0f} min ago" if age >= 1 else "Saved just now"
    except OSError:
        saved = "Not saved yet"
    seg = NSSegmentedControl.alloc().initWithFrame_(NSMakeRect(w - dw.PAD - SHOW_W, h - 58, SHOW_W, 24))
    seg.setSegmentCount_(2)
    for i, (label, tip) in enumerate((
            ("In use", "Only enabled tracks that hold MIDI or audio"),
            ("Everything", "Every track out of place, empty and disabled ones too"))):
        count = len(to_sort(moves, bool(i)))
        seg.setLabel_forSegment_(f"{label}  {count}", i)
        seg.setWidth_forSegment_(SHOW_W / 2 - 3, i)
        seg.cell().setToolTip_forSegment_(tip, i)
    seg.setSelectedSegment_(int(everything))
    seg.setTarget_(ctl)
    seg.setAction_("switchTracks:")
    seg.setAutoresizingMask_(dw.NSViewMinXMargin | dw.NSViewMinYMargin)
    bg.addSubview_(seg)
    ctl.show = seg
    sub = dw._text(f"{saved} · {subtitle(moves, everything, len(moved))}",
                   NSMakeRect(dw.PAD, h - 80, w - 2 * dw.PAD, 16), size=12,
                   color=NSColor.secondaryLabelColor())
    sub.setAutoresizingMask_(dw.NSViewWidthSizable | dw.NSViewMinYMargin)
    bg.addSubview_(sub)

    # bottom row, as in the Routing tab: Sort on the left, Rescan and Done on the right
    go = NSButton.buttonWithTitle_target_action_("Sort", ctl, "sort:")
    go.setFrame_(NSMakeRect(dw.PAD, 12, 150, 28))
    bg.addSubview_(go)
    done = NSButton.buttonWithTitle_target_action_("Done", panel, "performClose:")
    done.setFrame_(NSMakeRect(w - dw.PAD - 90, 12, 90, 28))
    done.setAutoresizingMask_(dw.NSViewMinXMargin)
    bg.addSubview_(done)
    again = NSButton.buttonWithTitle_target_action_("Rescan", ctl, "rescan:")
    again.setFrame_(NSMakeRect(w - dw.PAD - 90 - 8 - 130, 12, 130, 28))
    again.setAutoresizingMask_(dw.NSViewMinXMargin)
    again.setToolTip_("Read the saved project again (after Fix Outputs: save in Cubase first)")
    bg.addSubview_(again)
    status = dw._text(f"{len(moved)} sorted since the last save: {UNSAVED}" if moved else
                      "Ends with only the folders in use open, disabled tracks and channels hidden",
                      NSMakeRect(dw.PAD, 46, w - 2 * dw.PAD, 16), size=11,
                      color=NSColor.tertiaryLabelColor())
    status.setAutoresizingMask_(dw.NSViewWidthSizable)
    bg.addSubview_(status)
    ctl.button, ctl.status, ctl.panel, ctl.again = go, status, panel, again

    scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 66, w, h - dw.TOP - 66))
    scroll.setHasVerticalScroller_(True)
    scroll.setAutohidesScrollers_(True)
    scroll.setDrawsBackground_(False)
    scroll.contentView().setDrawsBackground_(False)
    scroll.setAutoresizingMask_(dw.NSViewWidthSizable | dw.NSViewHeightSizable)
    doc, _ = _list_view(moves, w, ctl)
    scroll.setDocumentView_(doc)
    bg.addSubview_(scroll)

    _open.append((panel, ctl))
    ctl.refresh()
    ow.set_label(ow.SORT, ow.badge(ow.SORT, n))
    if dirty:
        ctl.outputs_changed(dirty)
    if select:
        ow.select(ow.SORT)
    ow.front()
    return panel
