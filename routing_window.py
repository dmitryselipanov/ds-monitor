"""The Check Routing result window: a translucent panel in the style of Tracks with Data.
The cue's name, a one-line summary, then one section per kind of slip (what's wrong and what
to do), each listing the tracks with where they go now and the suggested output
(routing_fix). Tick the rows to fix (where nothing can be suggested, pick a group: type a
few letters of its name, group_picker) and press Fix N Outputs: routing_apply changes them in Cubase, one after another,
through each track's Channel Settings. Main thread only (the fixing runs on a thread).
"""

import threading

import objc
from AppKit import (NSApp, NSButton, NSColor, NSFont, NSFontAttributeName, NSMakeRect, NSPanel, NSPasteboard,
                    NSPopUpButton, NSScreen, NSScrollView, NSSegmentedControl, NSView,
                    NSVisualEffectView)
import bisect

from data_window import (KEY_A, KEY_DOWN, KEY_END, KEY_HOME, KEY_PAGE_DOWN, KEY_PAGE_UP, KEY_SPACE,
                         KEY_UP, NSButtonTypeSwitch, NSEventModifierFlagCommand,
                         NSEventModifierFlagShift)
from pick_model import Picker
from PyObjCTools.AppHelper import callAfter
from Foundation import NSObject, NSString

import group_picker
from cpr_routing import as_text, grouped, label, target
from group_search import offered, shorten
from data_window import (NSBackingStoreBuffered, NSControlSizeSmall, NSFloatingWindowLevel,
                         NSFontWeightBold, NSFontWeightMedium, NSPasteboardTypeString,
                         NSViewHeightSizable, NSViewMinXMargin, NSViewMinYMargin,
                         NSViewWidthSizable, NSVisualEffectBlendingModeBehindWindow,
                         NSVisualEffectMaterialHUDWindow, NSVisualEffectStateActive,
                         NSWindowCollectionBehaviorCanJoinAllSpaces,
                         NSWindowCollectionBehaviorFullScreenAuxiliary, NSWindowStyleMaskClosable,
                         NSWindowStyleMaskFullSizeContentView, NSWindowStyleMaskResizable,
                         NSWindowStyleMaskTitled, NSWindowTitleHidden, _Flipped, _text)

WIDTH = 640
PAD = 20
ROW = 24
HEAD_GAP = 18       # space above a section heading
HEADING = 24        # heading line + separator
HINT_LINE = 15      # one line of the grey "what to do" text
HINT_CHARS = 70     # rough characters per hint line at WIDTH
TOP = 92
TARGET_W = 180      # where the track goes now
SUGGEST_W = 220     # right-hand column: the output it should get (text, or a menu to pick)
CHECK_W = 24        # the tick box in front of a fixable row
MIN_FIX_W = 600     # narrowest the window can be with the Fix Outputs column
PICK = "Pick a group…"
SHOW_W = 210        # the In use | Everything switch
SET_TICKED = "Group for ticked rows…"

_open = []          # panels and their controllers, kept so they aren't garbage-collected


class _RoutingController(NSObject):
    def initWithText_recheck_(self, text, recheck):
        self = objc.super(_RoutingController, self).init()
        if self is None:
            return None
        self.text, self.recheck = text, recheck
        self.items = []            # per fixable row: {fix, box, menu, name, sugg}
        self.picker = Picker(0)
        self.tops, self.heads, self.sections = [], [], []   # rows' and headings' y; (first, end)
        self.highlight = self.view = None
        self.dragging = False
        self.button = self.status = self.panel = None
        self.running, self.log = False, (lambda s: None)
        self.flip = None           # shows the other side of the switch
        self.everything = False
        return self

    def switchTracks_(self, sender):
        """In use | Everything: the same check, listed again."""
        if self.running or not self.flip:
            sender.setSelectedSegment_(int(self.everything))
            return
        callAfter(self.flip, sender.selectedSegment() == 1)      # after this click: the tab is rebuilt

    def copyList_(self, sender):
        pb = NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.setString_forType_(self.text, NSPasteboardTypeString)
        sender.setTitle_("Copied")

    def acceptAll_(self, sender):
        """Don't Warn Again: opening this cue no longer brings up the slips listed now."""
        try:
            self.accept()
        except Exception as e:
            self.log(f"[quiet] couldn't keep Don't Warn Again: {e}")
            self.status.setStringValue_(f"Couldn't save that: {e}")
            return
        sender.setEnabled_(False)
        self.status.setStringValue_("Opening this cue won't show these again. Check Routing still will.")

    def checkAgain_(self, sender):
        sender.setTitle_("Checking…")
        sender.setEnabled_(False)
        if self.recheck:
            self.recheck()

    # ── ticking (as in Tracks with Data: click, drag, shift-click, a heading, keys) ──
    @objc.python_method
    def chosen(self) -> list[dict]:
        """The ticked rows with a group: [{track, target, now}]."""
        out = []
        for it, on in zip(self.items, self.picker.on):
            t = str(it["menu"].titleOfSelectedItem() or "") if on else ""
            if t and t != PICK:
                out.append({"track": it["fix"]["track"], "target": t, "now": it["fix"]["now"]})
        return out

    @objc.python_method
    def count(self):
        if self.button is None:
            return
        n = len(self.chosen())
        self.button.setTitle_(f"Fix {n} Output{'s' if n != 1 else ''}" if n else "Fix Outputs")
        self.button.setEnabled_(bool(n) and not self.running)

    @objc.python_method
    def refresh(self, follow=False):
        for it, on in zip(self.items, self.picker.on):
            if bool(it["box"].state()) != on:
                it["box"].setState_(1 if on else 0)
        i = self.picker.cursor
        if self.highlight is not None:
            self.highlight.setHidden_(i is None)
            if i is not None:
                f = self.highlight.frame()
                f.origin.y = self.tops[i]
                self.highlight.setFrame_(f)
                if follow:
                    self.view.scrollRectToVisible_(NSMakeRect(0, self.tops[i] - HEADING, 1, ROW + HEADING))
        self.count()

    @objc.python_method
    def row_at(self, y) -> int:
        return max(0, bisect.bisect_right(self.tops, y) - 1)

    @objc.python_method
    def mouse_down(self, y, shift):
        if self.running or not self.items:
            return
        self.dragging = False
        for k, top in enumerate(self.heads):
            if top <= y < top + 22:
                self.picker.section(*self.sections[k])
                break
        else:
            i = self.row_at(y)
            if not (self.tops[i] <= y < self.tops[i] + ROW):
                return                                   # between rows, or a row to fix by hand
            self.picker.press(i, shift)
            self.dragging = True
        self.refresh()

    @objc.python_method
    def mouse_dragged(self, y):
        if self.dragging and not self.running and self.items:
            self.picker.drag(self.row_at(y))
            self.refresh()

    @objc.python_method
    def key_down(self, code, shift, command, page) -> bool:
        p, everything = self.picker, len(self.items)
        step = {KEY_UP: -everything if command else -1, KEY_DOWN: everything if command else 1,
                KEY_PAGE_UP: -page, KEY_PAGE_DOWN: page,
                KEY_HOME: -everything, KEY_END: everything}.get(code)
        if self.running or not self.items:
            return False
        if code == KEY_A and command:
            p.set_all(not shift)
        elif step is not None:
            p.move(step, shift)
        elif code == KEY_SPACE and not command:
            p.toggle()
        else:
            return False
        self.refresh(follow=code != KEY_A)
        return True

    @objc.python_method
    def picked(self, k):
        """A group was chosen in row k's picker: that ticks the row."""
        self.picker.on[k] = True
        self.refresh()

    @objc.python_method
    def set_ticked(self, name):
        """Group for ticked rows…: that group for every ticked row."""
        for it, on in zip(self.items, self.picker.on):
            if on:
                it["menu"].put(name)
        self.refresh()

    def fixOutputs_(self, sender):
        if self.running:                            # it's the Stop button while paused
            import front
            front.cancel.set()
            sender.setEnabled_(False)
            self.status.setStringValue_("Stopping…")
            return
        import organise_window
        organise_window.select(organise_window.ROUTING)
        fixes = self.chosen()
        if not fixes:
            return
        self.running = True
        self._run_title = str(sender.title())
        sender.setEnabled_(False)
        import front
        front.start_run(lambda on: callAfter(self.paused, on))
        for it in self.items:
            it["name"].setTextColor_(NSColor.labelColor())
            it["name"].setToolTip_("")
        self.status.setTextColor_(NSColor.secondaryLabelColor())
        self.status.setStringValue_(f"Fixing {len(fixes)}… move the mouse to pause")
        self.panel.setIgnoresMouseEvents_(True)       # clicks pass through to Cubase
        from data_window import _hand_to_cubase
        _hand_to_cubase()
        log = self.log

        def work():
            try:
                import routing_apply
                r = routing_apply.fix(fixes, note=lambda t: log(f"[routing] fix: {t}"),
                                      project=self.project)
            except Exception as e:
                r = {"changed": [], "already": [], "left": [], "stopped": f"Couldn't fix: {e}"}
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
        done = set(r["changed"]) | set(r.get("already", []))
        why = dict(r["left"])
        for k, it in enumerate(self.items):
            n = it["fix"]["track"]
            if n in done:
                self.picker.on[k] = False
                it["box"].setState_(0)
                it["box"].setEnabled_(False)
                it["name"].setTextColor_(NSColor.secondaryLabelColor())
                it["sugg"].setStringValue_("✓ " + ("fixed" if n in r["changed"] else "already there"))
                it["sugg"].setHidden_(False)
                if it["menu"] is not None:
                    it["menu"].setHidden_(True)
            elif n in why:
                it["name"].setTextColor_(NSColor.systemOrangeColor())
                it["name"].setToolTip_(why[n])
        text = f"Fixed {len(r['changed'])}"
        if r.get("already"):
            text += f" · {len(r['already'])} already right"
        if why:
            text += f" · {len(why)} not (orange, hover for why)"
        if r["stopped"]:
            text = f"Stopped, {text}. {r['stopped']}"
        elif done:
            text += "."
        self.status.setTextColor_(NSColor.systemOrangeColor() if r["stopped"] or why
                                  else NSColor.secondaryLabelColor())
        self.status.setStringValue_(text)
        self.status.setToolTip_("\n".join([text] + [f"{n}: {w}" for n, w in why.items()]))
        self.log(f"[routing] fix outputs: {text}" + "".join(f"; {n}: {w}" for n, w in why.items()))
        self.refresh()
        self.fixed = getattr(self, "fixed", set()) | done
        left = max(0, getattr(self, "n_issues", 0) - len(self.fixed))
        import organise_window as ow
        ow.set_label(ow.ROUTING, ow.badge(ow.ROUTING, left, ok=not left))
        if r["changed"] and not r["stopped"]:
            ow.outputs_fixed(len(r["changed"]))        # on to Sort: Save & Rescan



class _FixList(_Flipped):
    """The rows. It takes the clicks itself (the tick boxes only show the state), so a drag can
    run across rows, and the keys; the group menus in the rows still get their own clicks."""
    ctl = objc.ivar()

    def hitTest_(self, point):
        v = objc.super(_FixList, self).hitTest_(point)
        if v is None:
            return None
        p = v
        while p is not None and p is not self:
            if p.isKindOfClass_(NSPopUpButton):
                return v
            p = p.superview()
        return self

    def acceptsFirstMouse_(self, event):
        return True

    def acceptsFirstResponder(self):
        return True

    def mouseDownCanMoveWindow(self):
        return False

    @objc.python_method
    def _y(self, event):
        return self.convertPoint_fromView_(event.locationInWindow(), None).y

    def mouseDown_(self, event):
        self.window().makeKeyWindow()
        self.window().makeFirstResponder_(self)
        self.ctl.mouse_down(self._y(event), bool(event.modifierFlags() & NSEventModifierFlagShift))

    def mouseDragged_(self, event):
        self.autoscroll_(event)
        self.ctl.mouse_dragged(self._y(event))

    @objc.python_method
    def _key(self, event) -> bool:
        flags = event.modifierFlags()
        page = max(1, int(self.visibleRect().size.height // ROW) - 1)
        return self.ctl.key_down(event.keyCode(), bool(flags & NSEventModifierFlagShift),
                                 bool(flags & NSEventModifierFlagCommand), page)

    def keyDown_(self, event):
        if not self._key(event):
            objc.super(_FixList, self).keyDown_(event)

    def performKeyEquivalent_(self, event):
        # a menu bar app has no Edit menu, so ⌘A has to be caught here
        if (event.keyCode() == KEY_A and event.modifierFlags() & NSEventModifierFlagCommand
                and self.window().firstResponder() == self):
            return self._key(event)
        return False


def close_all():
    import organise_window
    organise_window.close()


def _fit(text: str, room: float, size: float) -> str:
    """text with its middle cut to fit: a send's effect (HALL, DLY) is the end of the name."""
    font = {NSFontAttributeName: NSFont.systemFontOfSize_(size)}
    return shorten(text, room - 6, lambda t: NSString.stringWithString_(t).sizeWithAttributes_(font).width)


def _hint_h(hint: str) -> int:
    return HINT_LINE * (1 + len(hint) // HINT_CHARS)


def _place(groups):
    """(item, y) for each heading / hint / row, and the list's total height."""
    y, placed = 4, []
    for kind, heading, hint, rows in groups:
        y += HEAD_GAP if placed else 0
        placed.append((("heading", heading, len(rows)), y))
        y += HEADING
        placed.append((("hint", hint), y))
        y += _hint_h(hint) + 6
        for r in rows:
            placed.append((("row", r), y))
            y += ROW
    return placed, y + 16


def _list_view(groups, w, fix_of=None, ctl=None, channels=()):
    """fix_of: issue → its routing_fix suggestion (None: the window only reports). channels: every
    group and FX channel of the project, for the pickers."""
    placed, list_h = _place(groups)
    fixing = fix_of is not None
    doc = (_FixList if fixing else _Flipped).alloc().initWithFrame_(NSMakeRect(0, 0, w, list_h))
    doc.setAutoresizingMask_(NSViewWidthSizable)
    if fixing:
        doc.ctl, ctl.view = ctl, doc
        hl = NSView.alloc().initWithFrame_(NSMakeRect(PAD - 6, 0, w - 2 * PAD + 12, ROW))
        hl.setWantsLayer_(True)
        hl.layer().setBackgroundColor_(NSColor.selectedContentBackgroundColor().colorWithAlphaComponent_(0.25).CGColor())
        hl.layer().setCornerRadius_(5)
        hl.setAutoresizingMask_(NSViewWidthSizable)
        hl.setHidden_(True)
        doc.addSubview_(hl)
        ctl.highlight = hl
    first_of_heading = None
    orange, secondary = NSColor.systemOrangeColor(), NSColor.secondaryLabelColor()
    tertiary = NSColor.tertiaryLabelColor()
    sx = w - PAD - SUGGEST_W if fixing else w - PAD      # the suggestion column
    tx = sx - (16 if fixing else 0) - TARGET_W            # where it goes now
    for it, y in placed:
        if it[0] == "heading":
            _, heading, n = it
            if fixing:                     # the previous heading's rows end here
                if first_of_heading is not None and len(ctl.items) > first_of_heading[1]:
                    ctl.heads.append(first_of_heading[0])
                    ctl.sections.append((first_of_heading[1], len(ctl.items)))
                first_of_heading = (y, len(ctl.items))
            h = _text(heading.upper(), NSMakeRect(PAD, y + 2, w - 2 * PAD - 44, 16), size=11,
                      weight=NSFontWeightBold, color=orange)
            h.setAutoresizingMask_(NSViewWidthSizable)
            c = _text(str(n), NSMakeRect(w - PAD - 40, y + 2, 40, 16), size=11,
                      weight=NSFontWeightBold, color=orange, right=True)
            c.setAutoresizingMask_(NSViewMinXMargin)
            line = NSView.alloc().initWithFrame_(NSMakeRect(PAD, y + 20, w - 2 * PAD, 1))
            line.setWantsLayer_(True)
            line.layer().setBackgroundColor_(NSColor.separatorColor().CGColor())
            line.setAutoresizingMask_(NSViewWidthSizable)
            for v in (h, c, line):
                doc.addSubview_(v)
        elif it[0] == "hint":
            hint = _text(it[1], NSMakeRect(PAD, y, w - 2 * PAD, _hint_h(it[1])), size=11,
                         color=secondary, wrap=True)
            hint.setAutoresizingMask_(NSViewWidthSizable)
            doc.addSubview_(hint)
        else:
            r = it[1]
            f = fix_of(r) if fixing else None
            nx = PAD + (CHECK_W if fixing else 0)
            name = _text(label(r), NSMakeRect(nx, y + 3, tx - nx - 12, 18),
                         size=13, weight=NSFontWeightMedium)
            name.setAutoresizingMask_(NSViewWidthSizable)
            name.setToolTip_(r.get("unsure") or "")
            doc.addSubview_(name)
            # plain text: Cubase's output buses have no colour of their own
            now = _text(_fit(target(r), TARGET_W, 12), NSMakeRect(tx, y + 4, TARGET_W, 17), size=12, color=secondary)
            now.setToolTip_(target(r))
            now.setAutoresizingMask_(NSViewMinXMargin)
            doc.addSubview_(now)
            if not fixing:
                continue
            arrow = _text("→", NSMakeRect(sx - 16, y + 4, 16, 16), size=12, color=tertiary)
            arrow.setAutoresizingMask_(NSViewMinXMargin)
            doc.addSubview_(arrow)
            sugg = _text(f["target"] or "", NSMakeRect(sx, y + 4, SUGGEST_W, 17), size=12)
            sugg.setAutoresizingMask_(NSViewMinXMargin)
            doc.addSubview_(sugg)
            if not f or not f.get("fixable"):
                sugg.setStringValue_(_fit((f or {}).get("hand") or "fix by hand", SUGGEST_W, 12))
                sugg.setTextColor_(tertiary)
                sugg.setToolTip_((f or {}).get("why") or "")
                continue
            box = NSButton.alloc().initWithFrame_(NSMakeRect(PAD, y + 3, 18, 18))   # as Tracks with Data
            box.setButtonType_(NSButtonTypeSwitch)
            box.setTitle_("")
            box.setEnabled_(True)
            doc.addSubview_(box)
            # every fixable row: a picker set to the suggestion (or "Pick a group…"), with a search
            sugg.setHidden_(True)
            menu = group_picker.GroupButton.alloc().initWithFrame_pullsDown_(
                NSMakeRect(sx - 3, y, SUGGEST_W + 6, 24), False)
            likely = f.get("menu") or ([f["target"]] if f["target"] else []) + list(f["choices"])
            menu.setup(PICK, offered(likely, channels), lambda _, k=len(ctl.items): ctl.picked(k), f["target"])
            if f["target"]:
                menu.put(f["target"])
            menu.explain(f.get("why") or "")
            menu.setAutoresizingMask_(NSViewMinXMargin)
            doc.addSubview_(menu)
            ctl.tops.append(y)
            ctl.items.append({"fix": f, "tick": bool(f["target"]) and not r.get("unsure"), "box": box, "menu": menu, "name": name, "sugg": sugg})
    if fixing:
        if first_of_heading is not None and len(ctl.items) > first_of_heading[1]:
            ctl.heads.append(first_of_heading[0])
            ctl.sections.append((first_of_heading[1], len(ctl.items)))
        ctl.picker = Picker(len(ctl.items))
        ctl.picker.on = [it["tick"] for it in ctl.items]      # suggested, and sure to matter: ticked
    return doc


def show(project: str, issues: list[dict], note: str = "", secs: float = 0.0, recheck=None,
         fixes: list[dict] | None = None, log=None, select=True, wrong_folder: int = 0,
         every: tuple | None = None, everything=False, accept=None, channels=()):
    """Fill the Routing tab of the Routing and Sort panel for `project` (organise_window).
    recheck: called by Check Again. fixes: routing_fix.fixes_for(issues …), in the same order,
    for the Fix Outputs column. select: bring the tab to the front. every: (issues, fixes) with the
    empty and disabled tracks too, for the In use | Everything switch (it opens on In use). accept: called by Don't Warn Again.
    channels: every group and FX channel of the project, for the group pickers."""
    import organise_window as ow
    used = (issues, fixes)
    if everything and every:
        issues, fixes = every
    groups = grouped(issues)
    note_h = (16 * (1 + len(note) // 66) + 2) if note else 0
    head_h = TOP + (note_h + 4 if note_h else 0)
    body_h = _place(groups)[1] if groups else 40
    needed = head_h + body_h + 66                      # + the status line and button row
    _open.clear()
    group_picker.close()
    panel, bg, w, h = ow.host(ow.ROUTING, project, needed)
    if recheck:
        ow._state["recheck"] = recheck
    fixing = bool(fixes)
    ctl = _RoutingController.alloc().initWithText_recheck_(as_text(project, issues, note), recheck)
    ctl.panel = panel
    ctl.n_issues = len(issues)
    ctl.project = project
    if log:
        ctl.log = log
    by_issue = {id(i): f for i, f in zip(issues, fixes or [])}
    fix_of = (lambda r: by_issue.get(id(r))) if fixes else None

    seg_w = SHOW_W + 8 if every else 0
    title = _text(project, NSMakeRect(PAD, h - 58, w - 2 * PAD - 80 - seg_w, 24), size=18,
                  weight=NSFontWeightBold)
    title.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
    bg.addSubview_(title)
    n = len(issues)
    when = f"  ·  checked in {secs:.0f}s" if secs >= 1 else ""
    if n:
        summary, color = f"⚠ {n} routing issue{'s' if n != 1 else ''}{when}", NSColor.systemOrangeColor()
    else:
        summary, color = f"✓ Routing OK{when}", NSColor.systemGreenColor()
    if wrong_folder:                   # the outputs are right, the folders aren't: Sort tab
        summary += (f"  ·  {wrong_folder} track{'s' if wrong_folder != 1 else ''} in the wrong "
                    "folder → Sort tab")
    sub = _text(summary, NSMakeRect(PAD, h - 78, w - 2 * PAD, 16), size=12, weight=NSFontWeightMedium, color=color)
    sub.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
    bg.addSubview_(sub)

    copy = NSButton.buttonWithTitle_target_action_("Copy", ctl, "copyList:")
    copy.setControlSize_(NSControlSizeSmall)
    copy.setFont_(NSFont.systemFontOfSize_(11))
    copy.setFrame_(NSMakeRect(w - PAD - 70, h - 56, 70, 22))
    copy.setAutoresizingMask_(NSViewMinXMargin | NSViewMinYMargin)
    bg.addSubview_(copy)

    if every:
        seg = NSSegmentedControl.alloc().initWithFrame_(
            NSMakeRect(w - PAD - 70 - seg_w, h - 58, SHOW_W, 24))
        seg.setSegmentCount_(2)
        for i, (label, tip, count) in enumerate((
                ("In use", "Only enabled tracks that hold MIDI or audio", len(used[0])),
                ("Everything", "Empty and disabled tracks too", len(every[0])))):
            seg.setLabel_forSegment_(f"{label}  {count}", i)
            seg.setWidth_forSegment_(SHOW_W / 2 - 3, i)
            seg.cell().setToolTip_forSegment_(tip, i)
        seg.setSelectedSegment_(int(everything))
        seg.setTarget_(ctl)
        seg.setAction_("switchTracks:")
        seg.setAutoresizingMask_(NSViewMinXMargin | NSViewMinYMargin)
        bg.addSubview_(seg)
        ctl.everything = everything
        ctl.flip = lambda on: show(project, used[0], note, secs, recheck, used[1], log, True,
                                   wrong_folder, every, on, accept, channels)

    top = TOP
    if note:
        nt = _text(note, NSMakeRect(PAD, h - top - note_h + 6, w - 2 * PAD, note_h), size=11,
                   color=NSColor.secondaryLabelColor(), wrap=True)
        nt.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
        bg.addSubview_(nt)
        top += note_h + 4

    # bottom row: Check Again (save in Cubase first) and Done
    done = NSButton.buttonWithTitle_target_action_("Done", panel, "performClose:")
    done.setFrame_(NSMakeRect(w - PAD - 90, 12, 90, 28))
    done.setAutoresizingMask_(NSViewMinXMargin)
    bg.addSubview_(done)
    if fixes and any(f.get("fixable") for f in fixes):
        fixb = NSButton.buttonWithTitle_target_action_("Fix Outputs", ctl, "fixOutputs:")
        fixb.setFrame_(NSMakeRect(PAD, 12, 150, 28))
        bg.addSubview_(fixb)
        ctl.button = fixb
    if accept and used[0]:
        ctl.accept = accept
        ok = NSButton.buttonWithTitle_target_action_("Don't Warn Again", ctl, "acceptAll:")
        ok.setFrame_(NSMakeRect(PAD + 158, 12, 140, 28))
        ok.setToolTip_("These are meant to be: don't show them when this cue is opened")
        bg.addSubview_(ok)
    if recheck:
        again = NSButton.buttonWithTitle_target_action_("Check Again", ctl, "checkAgain:")
        again.setFrame_(NSMakeRect(w - PAD - 90 - 8 - 120, 12, 120, 28))
        again.setAutoresizingMask_(NSViewMinXMargin)
        bg.addSubview_(again)
    batch_w = 250 if fixes and any(f.get("fixable") for f in fixes) else 0
    status = _text("Save in Cubase first, then Check Again" if recheck else "",
                   NSMakeRect(PAD, 46, w - 2 * PAD - batch_w, 16), size=11,
                   color=NSColor.tertiaryLabelColor())
    if batch_w:
        every = list(dict.fromkeys(g for f in fixes if f.get("fixable") for g in (f.get("menu") or [])))
        batch = group_picker.GroupButton.alloc().initWithFrame_pullsDown_(
            NSMakeRect(w - PAD - batch_w + 6, 41, batch_w - 6, 24), False)
        batch.setup(SET_TICKED, offered(sorted(every), channels), ctl.set_ticked, keep=False)
        batch.setToolTip_("Pick a group here to give it to every ticked row at once")
        batch.setAutoresizingMask_(NSViewMinXMargin)
        bg.addSubview_(batch)
    status.setAutoresizingMask_(NSViewWidthSizable)
    bg.addSubview_(status)
    ctl.status = status

    if groups:
        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 66, w, h - top - 66))
        scroll.setHasVerticalScroller_(True)
        scroll.setAutohidesScrollers_(True)
        scroll.setDrawsBackground_(False)
        scroll.contentView().setDrawsBackground_(False)
        scroll.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
        scroll.setDocumentView_(_list_view(groups, w, fix_of, ctl, channels))
        bg.addSubview_(scroll)
    else:
        more = len(every[0]) if every else 0
        ok = _text("No issues in tracks added or changed since the template."
                   + (f" {more} on unused tracks, under Everything." if more else ""),
                   NSMakeRect(PAD, h - top - 20, w - 2 * PAD, 16), size=12,
                   color=NSColor.secondaryLabelColor())
        ok.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
        bg.addSubview_(ok)

    ctl.refresh()
    _open.append((panel, ctl))
    n = len(issues)
    ow.set_label(ow.ROUTING, ow.badge(ow.ROUTING, n, ok=not n))
    if select:
        ow.select(ow.ROUTING)
    ow.front()
    return panel


def placeholder(project: str, recheck=None, text: str = "Routing not checked for this cue yet."):
    """The Routing tab before a check: a line and Check Routing."""
    import organise_window as ow
    _open.clear()
    panel, bg, w, h = ow.host(ow.ROUTING, project, 200)
    title = _text(project, NSMakeRect(PAD, h - 58, w - 2 * PAD, 24), size=18, weight=NSFontWeightBold)
    title.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
    bg.addSubview_(title)
    sub = _text(text, NSMakeRect(PAD, h - 80, w - 2 * PAD, 16), size=12,
                color=NSColor.secondaryLabelColor())
    sub.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
    bg.addSubview_(sub)
    recheck = recheck or ow._state.get("recheck")
    ctl = _RoutingController.alloc().initWithText_recheck_(text, recheck)
    ctl.panel = panel
    if recheck:
        go = NSButton.buttonWithTitle_target_action_("Check Routing", ctl, "checkAgain:")
        go.setFrame_(NSMakeRect(PAD, 12, 150, 28))
        bg.addSubview_(go)
    done = NSButton.buttonWithTitle_target_action_("Done", panel, "performClose:")
    done.setFrame_(NSMakeRect(w - PAD - 90, 12, 90, 28))
    done.setAutoresizingMask_(NSViewMinXMargin)
    bg.addSubview_(done)
    ctl.status = sub
    _open.append((panel, ctl))
    ow.set_label(ow.ROUTING, ow.ROUTING)
    return panel
