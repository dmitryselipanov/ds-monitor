"""The "Tracks with Data" window: a translucent panel that floats above Cubase and lists the
tracks of a cue that play (MIDI or audio), under template-section headings in track-list
order, with fully muted tracks in their own list at the end. Tick tracks with the mouse (click,
drag, shift-click, a heading for its section) or keys (pick_model) and "Select in Cubase" ticks
the same ones in Import Tracks from Project (import_select). The search box leaves only the tracks
with that name. Main thread only, except the selecting itself.

Uses AppKit through PyObjC, which rumps already brings in.
"""

import bisect
import threading
from pathlib import Path

import AppKit
import objc
from AppKit import (NSApp, NSButton, NSColor, NSFont, NSMakeRect, NSOpenPanel, NSPanel, NSScreen,
                    NSPasteboard, NSScrollView, NSSearchField, NSTextField, NSView, NSVisualEffectView)
from Foundation import NSObject, NSURL
from PyObjCTools.AppHelper import callAfter

from pick_model import SearchPicker
from tracks_with_data import COLOURS, DARK_TEXT, as_text, detail, report, sections, select_hint


def _const(name, value):
    """AppKit constants by name, with Apple's documented value if this PyObjC lacks it."""
    return getattr(AppKit, name, value)


NSBackingStoreBuffered = _const("NSBackingStoreBuffered", 2)
NSFloatingWindowLevel = _const("NSFloatingWindowLevel", 3)
NSModalResponseOK = _const("NSModalResponseOK", 1)
NSPasteboardTypeString = _const("NSPasteboardTypeString", "public.utf8-plain-text")
NSViewMinXMargin = _const("NSViewMinXMargin", 1)
NSViewWidthSizable = _const("NSViewWidthSizable", 2)
NSViewMinYMargin = _const("NSViewMinYMargin", 8)
NSViewHeightSizable = _const("NSViewHeightSizable", 16)
NSTextAlignmentRight = _const("NSTextAlignmentRight", 2)
NSEventModifierFlagShift = _const("NSEventModifierFlagShift", 1 << 17)
NSButtonTypeSwitch = _const("NSButtonTypeSwitch", 3)
NSLineBreakByTruncatingTail = _const("NSLineBreakByTruncatingTail", 4)
NSControlSizeSmall = _const("NSControlSizeSmall", 1)
NSWindowCollectionBehaviorCanJoinAllSpaces = _const("NSWindowCollectionBehaviorCanJoinAllSpaces", 1)
NSWindowCollectionBehaviorFullScreenAuxiliary = _const("NSWindowCollectionBehaviorFullScreenAuxiliary", 256)
NSWindowStyleMaskTitled = _const("NSWindowStyleMaskTitled", 1)
NSWindowStyleMaskClosable = _const("NSWindowStyleMaskClosable", 2)
NSWindowStyleMaskResizable = _const("NSWindowStyleMaskResizable", 8)
NSWindowStyleMaskFullSizeContentView = _const("NSWindowStyleMaskFullSizeContentView", 1 << 15)
NSWindowTitleHidden = _const("NSWindowTitleHidden", 1)
NSVisualEffectMaterialHUDWindow = _const("NSVisualEffectMaterialHUDWindow", 13)
NSVisualEffectBlendingModeBehindWindow = _const("NSVisualEffectBlendingModeBehindWindow", 0)
NSVisualEffectStateActive = _const("NSVisualEffectStateActive", 1)
NSFontWeightMedium = _const("NSFontWeightMedium", 0.23)
NSFontWeightSemibold = _const("NSFontWeightSemibold", 0.3)
NSFontWeightBold = _const("NSFontWeightBold", 0.4)

WIDTH = 440
PAD = 20            # left/right margin
ROW = 24            # track row height
BOX = 22            # room for a row's checkbox
KEY_A, KEY_SPACE, KEY_HOME, KEY_PAGE_UP, KEY_END, KEY_PAGE_DOWN = 0, 49, 115, 116, 119, 121
KEY_DOWN, KEY_UP = 125, 126
KEY_F = 3
EDIT_KEYS = {KEY_A: "selectAll:", 7: "cut:", 8: "copy:", 9: "paste:"}     # A X C V
NSEventModifierFlagCommand = 1 << 20
HEAD_GAP = 14       # space above a section heading
HEADING = 26        # section heading height (bar 22 + 4 below)
TOP = 92            # title area (below the window's traffic lights)
FRAME_NAME = "DSTracksWithData"     # the remembered window position (tests leave it alone)
SEARCH = 32         # the search box and the space under it

_open = []          # panels and their controllers: kept here so they aren't garbage-collected

log = lambda msg: None      # monitor.py sets this to its log()


class _Flipped(NSView):
    def isFlipped(self):
        return True


class _Controller(NSObject):
    def initWithText_(self, text):
        self = objc.super(_Controller, self).init()
        if self is None:
            return None
        self.text = text
        self.boxes, self.names, self.labels = [], [], []      # one per track row, in order
        self.hints = {}                                       # name → select_hint (import_select)
        self.picker = SearchPicker([])
        self.items = []                                       # (item, its views) in order
        # for the rows shown: (first row, end row) per heading, y of each row / each heading
        self.sections, self.tops, self.heads = [], [], []
        self.search, self.query = None, ""
        self.summary = ""
        self.highlight = self.view = None
        self.button = self.status = self.panel = None
        self.running = False
        return self

    @objc.python_method
    def refresh(self, follow=False):
        """Show the picker's ticks and cursor (follow: scroll the cursor into view)."""
        for box, on in zip(self.boxes, self.picker.ticks()):
            if bool(box.state()) != on:
                box.setState_(1 if on else 0)
        i = self.picker.cursor
        self.highlight.setHidden_(i is None)
        if i is not None:
            frame = self.highlight.frame()
            frame.origin.y = self.tops[i]
            self.highlight.setFrame_(frame)
            if follow:
                # with its heading's height above, so a section's first row shows its name
                self.view.scrollRectToVisible_(
                    NSMakeRect(0, self.tops[i] - HEADING, 1, ROW + HEADING))
        self._count()
        if self.query:                              # the hidden ticks may have changed
            self._summarize()

    @objc.python_method
    def _count(self):
        n = len(self.chosen())
        self.button.setTitle_(f"Select {n} in Cubase" if n else "Select in Cubase")
        self.button.setEnabled_(bool(n) and not self.running)

    @objc.python_method
    def chosen(self) -> list[str]:
        """Every ticked track, also those the search hides."""
        return [name for name, on in zip(self.names, self.picker.ticks()) if on]

    @objc.python_method
    def lay_out(self):
        """Put the rows the search leaves, and their headings, one under the other."""
        shown, row, kept = set(self.picker.shown), 0, []
        for it, views in self.items:
            if it[0] == "heading":
                n = sum(i in shown for i in range(row, row + it[2]))
                if n:
                    kept.append((("heading", it[1], n), views))
                    views[-1][0].setStringValue_(str(n))
                visible = bool(n)
            else:
                visible = row in shown
                if visible:
                    kept.append((it, views))
                row += 1
            for view, _ in views:
                view.setHidden_(not visible)
        placed, height = _place([it for it, _ in kept])
        self.sections, self.tops, self.heads = [], [], []
        for (it, y), (_, views) in zip(placed, kept):
            for view, dy in views:
                view.setFrameOrigin_((view.frame().origin.x, y + dy))
            if it[0] == "heading":
                self.sections.append((len(self.tops), len(self.tops) + it[2]))
                self.heads.append(y)
            else:
                self.tops.append(y)
        self.view.setFrameSize_((self.view.frame().size.width, height))

    @objc.python_method
    def filter(self):
        """Show only the tracks whose name has what's typed in the search box."""
        query = str(self.search.stringValue()).strip()
        if self.running or query == self.query:
            return
        self.query = query
        self.picker.search(query)
        self.lay_out()
        self.view.scrollPoint_((0, 0))
        self.refresh()
        self._summarize()

    @objc.python_method
    def _summarize(self):
        """The line under the title while searching: how many are shown, and ticked but hidden."""
        text = self.summary
        if self.query:
            n = len(self.picker.shown)
            text = f"{n} of {len(self.names)} tracks" if n else "No track with that name"
            hidden = self.picker.hidden_ticks()
            if hidden:
                text += f" · {hidden} ticked hidden"
        self.status.setTextColor_(NSColor.secondaryLabelColor())
        self.status.setToolTip_(None)
        self.status.setStringValue_(text)

    def searched_(self, sender):                    # the box's clear button and Esc
        self.filter()

    def controlTextDidChange_(self, note):
        self.filter()

    def control_textView_doCommandBySelector_(self, control, text_view, command):
        """↓ or Return in the search box: on to the first track found (space ticks it)."""
        if str(command) not in ("moveDown:", "insertNewline:") or not self.tops:
            return False
        self.filter()
        self.panel.makeFirstResponder_(self.view)
        if self.picker.cursor is None:
            self.picker.move(1)
        self.refresh(follow=True)
        return True

    @objc.python_method
    def row_at(self, y) -> int:
        """The row at height y, or the nearest one (a drag can leave the list)."""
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
            i = self.row_at(y)
            if not (self.tops and self.tops[i] <= y < self.tops[i] + ROW):
                return                                        # between rows: nothing
            self.picker.press(i, shift)
            self.dragging = True
        self.refresh()

    @objc.python_method
    def mouse_dragged(self, y):
        if self.dragging and not self.running:
            self.picker.drag(self.row_at(y))
            self.refresh()

    @objc.python_method
    def key_down(self, code, shift, command, page) -> bool:
        """True if the key was one of the list's."""
        p, everything = self.picker, len(self.tops)
        step = {KEY_UP: -everything if command else -1, KEY_DOWN: everything if command else 1,
                KEY_PAGE_UP: -page, KEY_PAGE_DOWN: page,
                KEY_HOME: -everything, KEY_END: everything}.get(code)
        if self.running:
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

    def select_(self, sender):
        if self.running:                            # it's the Stop button while paused
            import front
            front.cancel.set()
            sender.setEnabled_(False)
            self.status.setStringValue_("Stopping…")
            return
        self.select_names(self.chosen())

    @objc.python_method
    def tick(self, names):
        """Tick these rows and select them in Cubase, as if by hand; a name the list doesn't
        have (no export of that version, or not playing) is still looked for in Cubase."""
        for i, name in enumerate(self.names):
            if name in names and not self.picker.ticks()[i]:
                self.picker.on[self.picker.shown.index(i)] = True
        self.refresh()
        self.select_names(names)

    @objc.python_method
    def select_names(self, names):
        if not names or self.running:
            return
        self.running = True
        self.search.setEnabled_(False)
        self._run_title = str(self.button.title())
        self.button.setEnabled_(False)
        import front
        front.start_run(lambda on: callAfter(self.paused, on))
        for label in self.labels:
            label.setTextColor_(NSColor.labelColor())
        self.status.setStringValue_("Selecting… move the mouse to pause")
        self.panel.setIgnoresMouseEvents_(True)     # clicks pass through to the dialog under it

        _hand_to_cubase()

        def progress(i, n, name):
            callAfter(self.status.setStringValue_, f"{i} of {n} · move the mouse to pause")

        def work():
            try:
                import import_select
                result = import_select.run(names, progress,
                                           note=lambda text: log(f"[data] select: {text}"),
                                           hints={n: self.hints.get(n) for n in names})
            except Exception as e:
                result = {"done": [], "skipped": [], "stopped": f"Couldn't select: {e}"}
            callAfter(self.finished, result)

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
    def finished(self, result):
        import front
        front.end_run()
        self.running = False
        self.search.setEnabled_(True)
        self.panel.setIgnoresMouseEvents_(False)
        why = dict(result["skipped"])
        if any(name in why for i, name in enumerate(self.names) if i not in set(self.picker.shown)):
            self.search.setStringValue_("")         # so every orange track can be seen
            self.filter()
        for name, label in zip(self.names, self.labels):
            if name in why:
                label.setTextColor_(NSColor.systemOrangeColor())
                label.setToolTip_(why[name])
        text = f"{len(result['done'])} selected"
        if why:
            text += f" · {len(why)} not (orange)"
        if result["stopped"]:       # first and orange: the end of a long line is cut off
            text = f"Stopped, {text}. {result['stopped']}"
        self.status.setTextColor_(NSColor.systemOrangeColor() if result["stopped"]
                                  else NSColor.secondaryLabelColor())
        self.status.setStringValue_(text)
        self.status.setToolTip_("\n".join([text] + [f"{n}: {w}" for n, w in why.items()]))
        log(f"[data] select in Cubase: {text}"
            + "".join(f"; {n}: {w}" for n, w in why.items()))
        self._count()

    def copyList_(self, sender):
        pb = NSPasteboard.generalPasteboard()
        pb.clearContents()
        pb.setString_forType_(self.text, NSPasteboardTypeString)
        sender.setTitle_("Copied")

    def windowWillClose_(self, note):
        for i, (panel, ctl) in enumerate(_open):
            if ctl is self:
                _open.pop(i)
                break


def _warm_up():
    """So Select in Cubase starts straight away."""
    try:
        import import_select
        import_select.warm_up()
    except Exception as e:
        log(f"[data] couldn't prepare text reading: {e}")


def _hand_to_cubase():
    """Clicking the panel made DS Monitor the active app; newer macOS only lets the active
    app hand that on, so do it here (main thread). import_select checks that it worked."""
    for app in AppKit.NSWorkspace.sharedWorkspace().runningApplications():
        if str(app.localizedName() or "").startswith("Cubase"):
            if NSApp.respondsToSelector_("yieldActivationToApplication:"):
                NSApp.yieldActivationToApplication_(app)
            app.activateWithOptions_(AppKit.NSApplicationActivateIgnoringOtherApps)
            return


def choose_project(start_dir: Path | None) -> Path | None:
    """File chooser for the cue to import from (.cpr, or its .xml export)."""
    panel = NSOpenPanel.openPanel()
    panel.setTitle_("Tracks with Data: pick the cue to import from")
    panel.setPrompt_("Show Tracks")
    panel.setCanChooseFiles_(True)
    panel.setCanChooseDirectories_(False)
    panel.setAllowsMultipleSelection_(False)
    panel.setAllowedFileTypes_(["cpr", "xml"])
    if start_dir and start_dir.exists():
        panel.setDirectoryURL_(NSURL.fileURLWithPath_(str(start_dir)))
    NSApp.activateIgnoringOtherApps_(True)
    if panel.runModal() != NSModalResponseOK:
        return None
    url = panel.URLs()[0] if panel.URLs() else None
    return Path(url.path()) if url else None


def _text(text, frame, size=13, weight=None, color=None, right=False, wrap=False):
    f = NSTextField.alloc().initWithFrame_(frame)
    f.setStringValue_(text)
    f.setBezeled_(False)
    f.setDrawsBackground_(False)
    f.setEditable_(False)
    f.setSelectable_(False)
    if weight is None:
        f.setFont_(NSFont.systemFontOfSize_(size))
    else:
        f.setFont_(NSFont.systemFontOfSize_weight_(size, weight))
    f.setTextColor_(color or NSColor.labelColor())
    if right:
        f.setAlignment_(NSTextAlignmentRight)
    if not wrap:
        f.cell().setLineBreakMode_(NSLineBreakByTruncatingTail)
        f.cell().setUsesSingleLineMode_(True)
    return f


def _layout(rep) -> list[tuple]:
    """("heading", title, count) / ("row", row, muted) items in display order."""
    items = []
    for title, rows in sections(rep["rows"]):
        items.append(("heading", title, len(rows)))
        items += [("row", r, False) for r in rows]
    if rep["muted"]:
        items.append(("heading", "Muted", len(rep["muted"])))
        items += [("row", r, True) for r in rep["muted"]]
    return items


def _place(items):
    """(item, y) for each item, and the list's total height."""
    y, placed = 4, []
    for it in items:
        if it[0] == "heading":
            y += HEAD_GAP if placed else 0
            placed.append((it, y))
            y += HEADING
        else:
            placed.append((it, y))
            y += ROW
    return placed, y + 16


class _TrackList(_Flipped):
    """The rows. It takes every click itself (the checkboxes only show the state), so a drag
    can run across rows, and the keys."""
    ctl = objc.ivar()

    def hitTest_(self, point):
        return self if objc.super(_TrackList, self).hitTest_(point) is not None else None

    def acceptsFirstMouse_(self, event):
        return True

    def acceptsFirstResponder(self):
        return True

    def mouseDownCanMoveWindow(self):
        return False                  # a drag selects rows; the title area still moves the window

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
            objc.super(_TrackList, self).keyDown_(event)

    def performKeyEquivalent_(self, event):
        # a menu bar app has no Edit menu, so ⌘A has to be caught here
        if (event.keyCode() == KEY_A and event.modifierFlags() & NSEventModifierFlagCommand
                and self.window().firstResponder() == self):
            return self._key(event)
        return False


class _TrackSearch(NSSearchField):
    """The search box. A menu bar app has no Edit menu, so its ⌘ keys are caught here; ⌘F puts
    the cursor in it from anywhere in the panel."""

    def performKeyEquivalent_(self, event):
        flags, code = event.modifierFlags(), event.keyCode()
        if flags & NSEventModifierFlagCommand and self.isEnabled():
            if code == KEY_F:
                self.window().makeFirstResponder_(self)
                return True
            editor = self.currentEditor()
            if editor is not None and code in EDIT_KEYS:
                return bool(NSApp.sendAction_to_from_(EDIT_KEYS[code], editor, self))
        return objc.super(_TrackSearch, self).performKeyEquivalent_(event)


def _list_view(items, w, ctl):
    """The scrolling list: section headings and track rows, laid out top to bottom."""
    doc = _TrackList.alloc().initWithFrame_(NSMakeRect(0, 0, w, 40))
    doc.setAutoresizingMask_(NSViewWidthSizable)
    doc.ctl, ctl.view = ctl, doc
    cursor = NSView.alloc().initWithFrame_(NSMakeRect(PAD - 6, 0, w - 2 * PAD + 12, ROW))
    cursor.setWantsLayer_(True)
    cursor.layer().setCornerRadius_(5)
    cursor.layer().setBackgroundColor_(NSColor.colorWithWhite_alpha_(0.5, 0.35).CGColor())
    cursor.setAutoresizingMask_(NSViewWidthSizable)
    cursor.setHidden_(True)
    doc.addSubview_(cursor)                  # first, so it lies behind the row's text
    ctl.highlight = cursor
    secondary, tertiary = NSColor.secondaryLabelColor(), NSColor.tertiaryLabelColor()
    # each item's views with their offset from its top; lay_out puts them in place
    for it in items:
        if it[0] == "heading":
            _, title, n = it
            hexcol = COLOURS.get(title)
            if hexcol:                        # the family's folder colour as a full-width bar
                r_, g_, b_ = (int(hexcol[i:i + 2], 16) / 255 for i in (1, 3, 5))
                bar = NSView.alloc().initWithFrame_(NSMakeRect(PAD - 6, 0, w - 2 * PAD + 12, 22))
                bar.setWantsLayer_(True)
                bar.layer().setCornerRadius_(5)
                bar.layer().setBackgroundColor_(
                    NSColor.colorWithSRGBRed_green_blue_alpha_(r_, g_, b_, 1.0).CGColor())
                bar.setAutoresizingMask_(NSViewWidthSizable)
                back = (bar, 0)
                tc = (NSColor.colorWithSRGBRed_green_blue_alpha_(0.08, 0.08, 0.08, 1.0)
                      if title in DARK_TEXT else NSColor.whiteColor())
            else:                             # Muted (and families without a colour): plain
                line = NSView.alloc().initWithFrame_(NSMakeRect(PAD, 21, w - 2 * PAD, 1))
                line.setWantsLayer_(True)
                line.layer().setBackgroundColor_(NSColor.separatorColor().CGColor())
                line.setAutoresizingMask_(NSViewWidthSizable)
                back = (line, 21)
                tc = secondary
            h = _text(title.upper(), NSMakeRect(PAD + 2, 3, w - 2 * PAD - 44, 16),
                      size=11, weight=NSFontWeightBold, color=tc)
            h.setAutoresizingMask_(NSViewWidthSizable)
            c = _text(str(n), NSMakeRect(w - PAD - 42, 3, 40, 16), size=11,
                      weight=NSFontWeightBold, color=tc, right=True)
            c.setAutoresizingMask_(NSViewMinXMargin)
            views = [back, (h, 3), (c, 3)]    # the count last: lay_out changes it
        else:
            _, r, muted = it
            dw = 130
            box = NSButton.alloc().initWithFrame_(NSMakeRect(PAD, 3, 18, 18))
            box.setButtonType_(NSButtonTypeSwitch)
            box.setTitle_("")
            name = _text(r["name"], NSMakeRect(PAD + BOX, 3, w - 2 * PAD - BOX - dw - 8, 18), size=13,
                         weight=NSFontWeightMedium, color=secondary if muted else None)
            name.setAutoresizingMask_(NSViewWidthSizable)
            info = _text(detail(r), NSMakeRect(w - PAD - dw, 5, dw, 16), size=11,
                         color=tertiary, right=True)
            info.setFont_(NSFont.monospacedDigitSystemFontOfSize_weight_(11, 0))
            info.setAutoresizingMask_(NSViewMinXMargin)
            views = [(box, 3), (name, 3), (info, 5)]
            ctl.boxes.append(box)
            ctl.names.append(r["name"])
            ctl.hints.setdefault(r["name"], select_hint(r))
            ctl.labels.append(name)
        for view, _ in views:
            doc.addSubview_(view)
        ctl.items.append((it, views))
    ctl.picker = SearchPicker(ctl.names)
    ctl.lay_out()
    return doc


def close_all():
    for panel, _ in list(_open):
        panel.close()


def show(path: Path, activate: bool = True, rep: dict | None = None, visible: bool = True):
    """Open a floating window with the tracks that play in the cue at `path` (.cpr or .xml).
    activate=False (opened by itself next to Cubase's import dialog): don't take the focus.
    rep: a report already built (off the main thread); visible=False: build it hidden."""
    rep = rep or report(path)
    items = _layout(rep)
    note_h = (16 * sum(1 + len(l) // 66 for l in rep["note"].split("\n")) + 2) if rep["note"] else 0
    head_h = TOP + (note_h + 4 if note_h else 0) + (SEARCH if items else 0)
    needed = head_h + max(_place(items)[1], 40)
    height = needed
    style = (NSWindowStyleMaskTitled | NSWindowStyleMaskClosable | NSWindowStyleMaskResizable
             | NSWindowStyleMaskFullSizeContentView)
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(80, 160, WIDTH, height), style, NSBackingStoreBuffered, False)
    panel.setTitle_(f"Tracks with Data: {rep['project']}")
    panel.setTitleVisibility_(NSWindowTitleHidden)
    panel.setTitlebarAppearsTransparent_(True)
    panel.setMovableByWindowBackground_(True)
    panel.setLevel_(NSFloatingWindowLevel)
    panel.setFloatingPanel_(True)
    panel.setHidesOnDeactivate_(False)       # stay visible while Cubase is in front
    panel.setReleasedWhenClosed_(False)
    panel.setCollectionBehavior_(NSWindowCollectionBehaviorCanJoinAllSpaces
                                 | NSWindowCollectionBehaviorFullScreenAuxiliary)
    panel.setMinSize_((320, 200))
    panel.setFrameAutosaveName_(FRAME_NAME)    # opens where it was last left
    ctl = _Controller.alloc().initWithText_(as_text(rep))
    panel.setDelegate_(ctl)

    # tall enough for the whole list (up to the screen's height), keeping the remembered
    # position's top edge and width; moved up if the list wouldn't fit below it
    screen = panel.screen() or NSScreen.mainScreen()
    if screen is not None:
        vis, f = screen.visibleFrame(), panel.frame()
        title_bar = f.size.height - panel.contentRectForFrameRect_(f).size.height
        hgt = min(needed + title_bar, vis.size.height)
        top_edge = min(f.origin.y + f.size.height, vis.origin.y + vis.size.height)
        y = max(vis.origin.y, top_edge - hgt)
        panel.setFrame_display_(NSMakeRect(f.origin.x, y, f.size.width, hgt), True)

    # lay everything out in the window's real size (the size set above, not `needed`, which
    # can be taller than the screen; laying out for `needed` put the title off the top)
    content = panel.contentRectForFrameRect_(panel.frame())
    w, h = content.size.width, content.size.height
    bg = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
    bg.setMaterial_(NSVisualEffectMaterialHUDWindow)
    bg.setBlendingMode_(NSVisualEffectBlendingModeBehindWindow)
    bg.setState_(NSVisualEffectStateActive)
    panel.setContentView_(bg)

    # title area: cue name, then a summary line, then any note (stale export in orange)
    title = _text(rep["project"], NSMakeRect(PAD, h - 58, w - 2 * PAD - 80, 24), size=18,
                  weight=NSFontWeightBold)
    title.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
    bg.addSubview_(title)
    if rep["export"]:
        summary = f"{len(rep['rows'])} tracks playing"
        if rep["muted"]:
            summary += f"  ·  {len(rep['muted'])} muted"
    else:
        summary = "No export found"
    sub = _text(summary, NSMakeRect(PAD, h - 78, w - 2 * PAD - 150, 16), size=12,
                color=NSColor.secondaryLabelColor())
    sub.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
    bg.addSubview_(sub)

    copy = NSButton.buttonWithTitle_target_action_("Copy", ctl, "copyList:")
    copy.setControlSize_(NSControlSizeSmall)
    copy.setFont_(NSFont.systemFontOfSize_(11))
    copy.setFrame_(NSMakeRect(w - PAD - 70, h - 56, 70, 22))
    copy.setAutoresizingMask_(NSViewMinXMargin | NSViewMinYMargin)
    bg.addSubview_(copy)

    pick = NSButton.buttonWithTitle_target_action_("Select in Cubase", ctl, "select:")
    pick.setControlSize_(NSControlSizeSmall)
    pick.setFont_(NSFont.systemFontOfSize_(11))
    pick.setFrame_(NSMakeRect(w - PAD - 140, h - 82, 140, 22))
    pick.setAutoresizingMask_(NSViewMinXMargin | NSViewMinYMargin)
    pick.setEnabled_(False)
    bg.addSubview_(pick)
    ctl.button, ctl.status, ctl.panel, ctl.summary = pick, sub, panel, summary

    top = TOP
    if rep["note"]:
        color = NSColor.systemOrangeColor() if rep["stale"] else NSColor.secondaryLabelColor()
        note = _text(rep["note"], NSMakeRect(PAD, h - top - note_h + 6, w - 2 * PAD, note_h),
                     size=11, color=color, wrap=True)
        note.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
        bg.addSubview_(note)
        top += note_h + 4

    search = _TrackSearch.alloc().initWithFrame_(NSMakeRect(PAD - 6, h - top - 24, w - 2 * PAD + 12, 24))
    search.setPlaceholderString_("Find a track")
    search.setAutoresizingMask_(NSViewWidthSizable | NSViewMinYMargin)
    search.setDelegate_(ctl)
    search.setTarget_(ctl)
    search.setAction_("searched:")
    ctl.search = search
    if items:                                # nothing to search without an export
        bg.addSubview_(search)
        top += SEARCH

    scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h - top))
    scroll.setHasVerticalScroller_(True)
    scroll.setAutohidesScrollers_(True)
    scroll.setDrawsBackground_(False)
    scroll.contentView().setDrawsBackground_(False)
    scroll.setAutoresizingMask_(NSViewWidthSizable | NSViewHeightSizable)
    scroll.setDocumentView_(_list_view(items, w, ctl))
    bg.addSubview_(scroll)


    _open.append((panel, ctl))
    panel.setInitialFirstResponder_(ctl.view)
    panel.makeFirstResponder_(ctl.view)
    threading.Thread(target=_warm_up, daemon=True).start()
    if activate:
        NSApp.activateIgnoringOtherApps_(True)
        panel.makeKeyAndOrderFront_(None)
    elif visible:
        panel.orderFrontRegardless()
    return panel
