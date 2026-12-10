"""The Sort into Folders panel: the loose tracks of the open project under the folders they'd
go to, all ticked. Untick what should stay (click, drag, shift-click, a heading for its
folder, or the keys of the Tracks with Data panel), then Sort. Tracks with no folder are
listed at the end, without a box. Main thread only, except the sorting itself.
"""

import threading
import time
from pathlib import Path

import objc
from AppKit import (NSApp, NSButton, NSColor, NSFont, NSMakeRect, NSPanel, NSScreen,
                    NSScrollView, NSView, NSVisualEffectView)
from Foundation import NSObject
from PyObjCTools.AppHelper import callAfter

import data_window as dw
from pick_model import Picker

WIDTH = 520
_open = []
log = lambda msg: None      # monitor.py sets this to its log()


def groups(moves: list[dict]) -> list[tuple[tuple | None, list[int]]]:
    """(folder path, indexes into moves) per folder, in the order folders first appear;
    the tracks with no folder last, under None."""
    out: dict = {}
    for i, m in enumerate(moves):
        out.setdefault(m["dest"], []).append(i)
    stay = out.pop(None, None)
    return list(out.items()) + ([(None, stay)] if stay else [])


def chosen_moves(moves: list[dict], ticked: set[int]) -> list[dict]:
    """The plan with unticked tracks kept in place but sent nowhere, so tracks that share a
    name still line up with the rows on screen."""
    return [m if i in ticked or not m["dest"] else dict(m, dest=None, why="unticked")
            for i, m in enumerate(moves)]


class _SortController(NSObject):
    def initWithMoves_(self, moves):
        self = objc.super(_SortController, self).init()
        if self is None:
            return None
        self.moves = moves
        self.index = []                 # moves index per tickable row
        self.boxes, self.labels, self.tops, self.heads, self.sections = [], [], [], [], []
        self.picker = Picker(0)
        self.highlight = self.view = self.button = self.status = self.panel = None
        self.running = False
        self.cpr = None
        return self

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
        self._run_title = str(sender.title())
        sender.setEnabled_(False)
        import front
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
        self.panel.setIgnoresMouseEvents_(False)
        meant = {self.moves[i]["name"] for k, i in enumerate(self.index) if self.picker.on[k]}
        left = {n: why for n, why in r["left"] if n in meant and why != "unticked"}
        moved = set(r["moved"])
        for k, i in enumerate(self.index):
            name, label = self.moves[i]["name"], self.labels[k]
            if name in left and name not in moved:
                label.setTextColor_(NSColor.systemOrangeColor())
                label.setToolTip_(left[name])
            elif name in moved and self.picker.on[k]:
                label.setTextColor_(NSColor.secondaryLabelColor())
                label.setToolTip_("Moved")
        text = f"Moved {len(r['moved'])} in {r.get('secs', 0):.0f} s"
        if left:
            text += f" · {len(left)} not (orange)"
        if r["stopped"]:
            text = f"Stopped, {text}. {r['stopped']}"
        self.status.setTextColor_(NSColor.systemOrangeColor() if r["stopped"] or left
                                  else NSColor.secondaryLabelColor())
        self.status.setStringValue_(text)
        self.status.setToolTip_("\n".join([text] + [f"{n}: {w}" for n, w in left.items()]))
        log(f"[sort] {text}" + "".join(f"; {n}: {w}" for n, w in left.items()))
        self._count()

    def rescan_(self, sender):
        """Read the saved file again (after fixing routing and saving) and rebuild the list."""
        if self.running:
            return
        import folder_plan
        cpr = self.cpr
        try:
            moves = folder_plan.plan_for(cpr)
        except Exception as e:
            self.status.setTextColor_(NSColor.systemOrangeColor())
            self.status.setStringValue_(f"Couldn't read {cpr.name}: {e}")
            return
        log(f"[sort] rescan {cpr.name}: {sum(1 for m in moves if m['dest'])} to sort")
        callAfter(show, cpr, moves)        # after this click: show() closes this panel

    def windowWillClose_(self, note):
        for i, (panel, ctl) in enumerate(_open):
            if ctl is self:
                _open.pop(i)
                break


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
    for dest, idx in groups(moves):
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
        info = dw._text(m["group"] or m["why"], NSMakeRect(w - dw.PAD - gw, y + 5, gw, 16), size=11,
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
    ctl.picker.set_all(True)
    return doc, y + 16


def close_all():
    for panel, _ in list(_open):
        panel.close()


def show(cpr: Path, moves: list[dict]):
    """The panel for the open project's saved file `cpr` and its plan."""
    close_all()
    style = (dw.NSWindowStyleMaskTitled | dw.NSWindowStyleMaskClosable
             | dw.NSWindowStyleMaskResizable | dw.NSWindowStyleMaskFullSizeContentView)
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(80, 160, WIDTH, 600), style, dw.NSBackingStoreBuffered, False)
    panel.setTitle_(f"Sort into Folders: {cpr.stem}")
    panel.setTitleVisibility_(dw.NSWindowTitleHidden)
    panel.setTitlebarAppearsTransparent_(True)
    panel.setMovableByWindowBackground_(True)
    panel.setLevel_(dw.NSFloatingWindowLevel)
    panel.setFloatingPanel_(True)
    panel.setHidesOnDeactivate_(False)
    panel.setReleasedWhenClosed_(False)
    panel.setCollectionBehavior_(dw.NSWindowCollectionBehaviorCanJoinAllSpaces
                                 | dw.NSWindowCollectionBehaviorFullScreenAuxiliary)
    panel.setMinSize_((380, 220))
    panel.setFrameAutosaveName_("DSSortIntoFolders")
    ctl = _SortController.alloc().initWithMoves_(moves)
    ctl.cpr = cpr
    panel.setDelegate_(ctl)

    doc_h = sum(dw.HEADING + dw.HEAD_GAP + dw.ROW * len(i) for _, i in groups(moves)) + 20
    needed = dw.TOP + doc_h
    screen = panel.screen() or NSScreen.mainScreen()
    if screen is not None:
        vis, f = screen.visibleFrame(), panel.frame()
        title_bar = f.size.height - panel.contentRectForFrameRect_(f).size.height
        hgt = min(needed + title_bar, vis.size.height)
        top_edge = min(f.origin.y + f.size.height, vis.origin.y + vis.size.height)
        panel.setFrame_display_(NSMakeRect(f.origin.x, max(vis.origin.y, top_edge - hgt),
                                           f.size.width, hgt), True)

    content = panel.contentRectForFrameRect_(panel.frame())
    w, h = content.size.width, content.size.height
    bg = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
    bg.setMaterial_(dw.NSVisualEffectMaterialHUDWindow)
    bg.setBlendingMode_(dw.NSVisualEffectBlendingModeBehindWindow)
    bg.setState_(dw.NSVisualEffectStateActive)
    panel.setContentView_(bg)

    title = dw._text(cpr.stem, NSMakeRect(dw.PAD, h - 58, w - 2 * dw.PAD - 200, 24), size=18,
                     weight=dw.NSFontWeightBold)
    title.setAutoresizingMask_(dw.NSViewWidthSizable | dw.NSViewMinYMargin)
    bg.addSubview_(title)
    age = (time.time() - cpr.stat().st_mtime) / 60
    sub = dw._text((f"Saved {age:.0f} min ago" if age >= 1 else "Saved just now")
                   + " · untick what should stay · fixed routing? save, then Rescan", NSMakeRect(dw.PAD, h - 80, w - 2 * dw.PAD, 16), size=12,
                   color=NSColor.secondaryLabelColor())
    sub.setAutoresizingMask_(dw.NSViewWidthSizable | dw.NSViewMinYMargin)
    bg.addSubview_(sub)

    go = NSButton.buttonWithTitle_target_action_("Sort", ctl, "sort:")
    go.setFont_(NSFont.systemFontOfSize_(12))
    go.setFrame_(NSMakeRect(w - dw.PAD - 100, h - 62, 100, 28))
    go.setAutoresizingMask_(dw.NSViewMinXMargin | dw.NSViewMinYMargin)
    bg.addSubview_(go)
    again = NSButton.buttonWithTitle_target_action_("Rescan", ctl, "rescan:")
    again.setFont_(NSFont.systemFontOfSize_(12))
    again.setFrame_(NSMakeRect(w - dw.PAD - 190, h - 62, 86, 28))
    again.setAutoresizingMask_(dw.NSViewMinXMargin | dw.NSViewMinYMargin)
    again.setToolTip_("Fixed some routing? Save in Cubase, then Rescan.")
    bg.addSubview_(again)
    ctl.button, ctl.status, ctl.panel = go, sub, panel

    scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h - dw.TOP))
    scroll.setHasVerticalScroller_(True)
    scroll.setAutohidesScrollers_(True)
    scroll.setDrawsBackground_(False)
    scroll.contentView().setDrawsBackground_(False)
    scroll.setAutoresizingMask_(dw.NSViewWidthSizable | dw.NSViewHeightSizable)
    doc, _ = _list_view(moves, w, ctl)
    scroll.setDocumentView_(doc)
    bg.addSubview_(scroll)

    _open.append((panel, ctl))
    panel.setInitialFirstResponder_(ctl.view)
    panel.makeFirstResponder_(ctl.view)
    ctl.refresh()
    NSApp.activateIgnoringOtherApps_(True)
    panel.makeKeyAndOrderFront_(None)
    return panel
