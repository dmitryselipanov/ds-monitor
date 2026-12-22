"""The Find a Sound window: type part of a track's name, see which cues play it. A small panel
over Cubase, opened by its shortcut, the menu or MetaGrid. The cursor stays in the search box:
↑ ↓ move through the cues, Return (or a double click) opens the chosen one on the Sounds page of
DS Scoring, ⌘Return (or Import) starts Cubase's Import Tracks from Project on it; Esc, the shortcut
again or a click outside closes. The panel takes the keys without making DS Monitor the active app,
so closing it leaves you in Cubase. Main thread only. Data: sound_find.py; importing: sound_import.py.
"""

import bisect
import threading

import objc
from AppKit import (NSBezierPath, NSButton, NSColor, NSEvent, NSFont, NSFontAttributeName,
                    NSForegroundColorAttributeName, NSMakeRect, NSMutableParagraphStyle, NSPanel,
                    NSParagraphStyleAttributeName, NSRectFill, NSScreen, NSScrollView, NSView,
                    NSVisualEffectView, NSWorkspace)
from Foundation import NSURL, NSIntersectsRect, NSObject, NSString
from PyObjCTools.AppHelper import callAfter

import activity
import data_window as dw
import sound_find

NONACTIVATING = 1 << 7            # NSWindowStyleMaskNonactivatingPanel
W, H = 460, 460
TOP, FOOT = 76, 30                # the search box and status above the list, the coverage below
HEIGHTS = {"film": 30, "track": 28, "cue": 22, "more": 28}
MOUSE_DOWNS = 1 << 1 | 1 << 3 | 1 << 25      # left, right and other button down
FRAME_NAME = "DSFindASound"       # the remembered position (tests leave it alone)
PLACEHOLDER = "Track, instrument or cue"
KEY_RETURN, KEY_ENTER = 36, 76

store = sound_find.Store()
log = lambda msg: None            # monitor.py sets this to its log()
on_import = lambda row: None      # monitor.py: import this cue's track into the open project
_state = {"panel": None, "ctl": None}


def items_for(found: dict) -> list[tuple]:
    """The list's lines, top to bottom: ("film", film), ("track", track), ("cue", row), ("more", n)."""
    out = []
    for f in found["films"]:
        out.append(("film", f))
        for t in f["tracks"]:
            out.append(("track", t))
            out += [("cue", r) for r in t["rows"]]
    if found["more"]:
        out.append(("more", found["more"]))
    return out


def _draw(text, x, y, w, size=12, weight=0, color=None, right=False):
    style = NSMutableParagraphStyle.alloc().init()
    style.setLineBreakMode_(dw.NSLineBreakByTruncatingTail)
    if right:
        style.setAlignment_(dw.NSTextAlignmentRight)
    font = (NSFont.monospacedDigitSystemFontOfSize_weight_(size, weight))
    NSString.stringWithString_(text).drawInRect_withAttributes_(
        NSMakeRect(x, y, w, size + 6),
        {NSFontAttributeName: font, NSForegroundColorAttributeName: color or NSColor.labelColor(),
         NSParagraphStyleAttributeName: style})


class _SoundList(NSView):
    """The results, drawn rather than built from views: they change with every letter typed."""
    ctl = objc.ivar()

    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, event):
        return True

    def mouseDownCanMoveWindow(self):
        return False

    def mouseDown_(self, event):
        y = self.convertPoint_fromView_(event.locationInWindow(), None).y
        self.ctl.click(y, event.clickCount() >= 2)

    def drawRect_(self, dirty):
        w, pad = self.bounds().size.width, dw.PAD + 2     # text fields draw 2 points in
        second, third = NSColor.secondaryLabelColor(), NSColor.tertiaryLabelColor()
        for i, ((kind, it), y) in enumerate(zip(self.ctl.items, self.ctl.tops)):
            if not NSIntersectsRect(dirty, NSMakeRect(0, y, w, HEIGHTS[kind])):
                continue
            if kind == "film":
                _draw(it["title"].upper(), pad, y + 9, w - 2 * pad, 11, dw.NSFontWeightBold, second)
                NSColor.separatorColor().set()
                NSRectFill(NSMakeRect(pad, y + 27, w - 2 * pad, 1))
            elif kind == "track":
                half = (w - 2 * pad) * 0.62
                _draw(it["track"], pad, y + 7, half - 8, 13, dw.NSFontWeightSemibold)
                _draw(it["tag"], pad + half, y + 8, w - 2 * pad - half, 11, 0, second, right=True)
            elif kind == "cue":
                if i == self.ctl.chosen:
                    NSColor.colorWithWhite_alpha_(0.5, 0.35).set()
                    NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                        NSMakeRect(pad - 6, y, w - 2 * pad + 12, HEIGHTS[kind]), 5, 5).fill()
                c = it["cue"]
                here = c["id"] == self.ctl.cue
                _draw(c.get("cue_number") or "–", pad + 12, y + 3, 56, 12, dw.NSFontWeightMedium,
                      NSColor.controlAccentColor() if here else None)
                _draw((c.get("title") or "") + ("  · open now" if here else ""), pad + 70, y + 3,
                      w - 2 * pad - 70 - 64, 12, 0, second)
                _draw("audio" if it["audio"] else sound_find.clock(it["secs"]), w - pad - 60, y + 4,
                      60, 11, 0, third, right=True)
            else:
                _draw(f"{it} more tracks: type another word", pad, y + 8, w - 2 * pad, 11, 0, third)


class _SoundSearch(dw._TrackSearch):
    """The search box, also taking ⌘Return (which never reaches doCommandBySelector)."""
    ctl = objc.ivar()

    def performKeyEquivalent_(self, event):
        if (event.keyCode() in (KEY_RETURN, KEY_ENTER)
                and event.modifierFlags() & dw.NSEventModifierFlagCommand):
            self.ctl.import_chosen()
            return True
        return objc.super(_SoundSearch, self).performKeyEquivalent_(event)


class _SoundController(NSObject):
    def init(self):
        self = objc.super(_SoundController, self).init()
        if self is None:
            return None
        self.panel = self.search = self.status = self.foot = self.view = self.importer = None
        self.items, self.tops = [], []
        self.chosen = None            # index in items of the chosen cue line
        self.name = self.cpr = None   # what Cubase has open
        self.film = self.cue = None   # its ids in DS Scoring
        self.track = None             # the selected track last searched for
        self.outside = None           # watches for clicks in other apps while the window is open
        return self

    @objc.python_method
    def opened(self, name, cpr, track=None):
        self.name, self.cpr = name, cpr
        sounds = store.load()
        if track and track != self.track:       # another track selected since: search for it
            self.track = track
            self.search.setStringValue_(sounds.query_for(track) if sounds else track)
        self.update()
        if store.stale():
            threading.Thread(target=self._refresh, daemon=True).start()

    @objc.python_method
    def watch_clicks(self):
        """Close on a click in another app: Cubase stays the active app while the window has the
        keys, so its own windows don't take them back when clicked. The click still lands there."""
        if self.outside is None:
            self.outside = NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(
                MOUSE_DOWNS, lambda event: self.panel.close())

    def windowWillClose_(self, note):
        if self.outside is not None:
            NSEvent.removeMonitor_(self.outside)
            self.outside = None

    @objc.python_method
    def _refresh(self):
        store.refresh()
        if store.error:
            log(f"[sounds] couldn't refresh: {store.error}")
        callAfter(self.update, True)

    @objc.python_method
    def update(self, keep=False):
        """Search again. keep: new data for the same words, so stay on the chosen cue."""
        sounds, query = store.sounds, str(self.search.stringValue()).strip()
        before = self.row() if keep else None
        self.film, self.cue = sounds.open_cue(self.name, self.cpr) if sounds else (None, None)
        found = sounds.search(query, self.film) if sounds else {"films": [], "more": 0, "tracks": 0, "cues": 0}
        self.items, self.tops, y = items_for(found), [], 0
        for kind, _ in self.items:
            self.tops.append(y)
            y += HEIGHTS[kind]
        cues = [i for i, (kind, _) in enumerate(self.items) if kind == "cue"]
        self.chosen = cues[0] if cues else None
        if before is not None:
            self.chosen = next((i for i in cues if self.items[i][1]["track"] == before["track"]
                                and self.items[i][1]["cue"]["id"] == before["cue"]["id"]), self.chosen)

        if not sounds:
            text = "Couldn't load the sounds" if store.error else "Loading…"
        elif not query:
            text = "Which cues play it: type part of a name"
        elif not found["tracks"]:
            text = "Not in any cue searched"
        else:
            t, c = found["tracks"], found["cues"]
            text = f"{t} track{'' if t == 1 else 's'} in {c} cue{'' if c == 1 else 's'}"
        self.status.setStringValue_(text)
        foot, tip = sounds.coverage(self.film) if sounds else "", None
        if sounds:
            tip = ("Only cues whose full track XML has been imported can be searched. In Cubase: "
                   "select all tracks, File › Export › Selected Tracks.")
        if store.error:
            old = f"List from {activity.ago(store.at)} · " if sounds else ""
            foot, tip = f"{old}couldn't refresh: {store.error}", store.error
        self.foot.setStringValue_(foot)
        self.foot.setToolTip_(tip)
        self.foot.setTextColor_(NSColor.systemOrangeColor() if store.error
                                else NSColor.tertiaryLabelColor())
        size = self.view.enclosingScrollView().contentSize()
        self.view.setFrameSize_((size.width, max(y + 10, size.height)))
        if not keep:
            self.view.scrollPoint_((0, 0))
        self.view.setNeedsDisplay_(True)
        self.importable()

    @objc.python_method
    def row(self):
        return self.items[self.chosen][1] if self.chosen is not None else None

    @objc.python_method
    def importable(self) -> bool:
        """Whether the chosen cue can be imported from (not the one open now); shows it."""
        row = self.row()
        ok = row is not None and row["cue"]["id"] != self.cue
        self.importer.setHidden_(row is None)
        self.importer.setEnabled_(ok)
        self.importer.setToolTip_("Import this track into the open project" if ok
                                  else "This cue is the one that's open")
        return ok

    def import_(self, sender):
        self.import_chosen()

    @objc.python_method
    def import_chosen(self):
        if self.importable():
            row = self.row()
            self.panel.close()
            on_import(row)

    @objc.python_method
    def move(self, step):
        cues = [i for i, (kind, _) in enumerate(self.items) if kind == "cue"]
        if not cues:
            return
        at = cues.index(self.chosen) if self.chosen in cues else 0
        self.chosen = cues[max(0, min(len(cues) - 1, at + step))]
        y = self.tops[self.chosen]
        above = HEIGHTS["film"] + HEIGHTS["track"]      # so a first cue shows its track's name
        self.view.scrollRectToVisible_(NSMakeRect(0, max(0, y - above), 1, above + HEIGHTS["cue"]))
        self.view.setNeedsDisplay_(True)
        self.importable()

    @objc.python_method
    def click(self, y, double):
        i = bisect.bisect_right(self.tops, y) - 1
        if i < 0 or self.items[i][0] != "cue" or y >= self.tops[i] + HEIGHTS["cue"]:
            return
        self.chosen = i
        self.view.setNeedsDisplay_(True)
        self.importable()
        if double:
            self.open_chosen()

    @objc.python_method
    def open_chosen(self):
        row = self.row()
        if row is None:
            return
        self.panel.close()
        NSWorkspace.sharedWorkspace().openURL_(NSURL.URLWithString_(sound_find.link(row)))

    def searched_(self, sender):                    # the box's × button
        self.update(True)

    def controlTextDidChange_(self, note):
        self.update()

    def control_textView_doCommandBySelector_(self, control, text_view, command):
        c = str(command)
        steps = {"moveDown:": 1, "moveUp:": -1, "scrollPageDown:": 10, "pageDown:": 10,
                 "scrollPageUp:": -10, "pageUp:": -10}
        if c in steps:
            self.move(steps[c])
        elif c == "insertNewline:":
            self.open_chosen()
        elif c == "cancelOperation:":
            self.panel.close()
        else:
            return False
        return True

    def windowDidResize_(self, note):
        size = self.view.enclosingScrollView().contentSize()
        bottom = self.tops[-1] + HEIGHTS[self.items[-1][0]] + 10 if self.items else 0
        self.view.setFrameSize_((size.width, max(bottom, size.height)))
        self.view.setNeedsDisplay_(True)


def _build():
    style = (dw.NSWindowStyleMaskTitled | dw.NSWindowStyleMaskClosable | dw.NSWindowStyleMaskResizable
             | dw.NSWindowStyleMaskFullSizeContentView | NONACTIVATING)
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(0, 0, W, H), style, dw.NSBackingStoreBuffered, False)
    panel.setTitle_("Find a Sound")
    panel.setTitlebarAppearsTransparent_(True)
    panel.setMovableByWindowBackground_(True)
    panel.setLevel_(dw.NSFloatingWindowLevel)
    panel.setFloatingPanel_(True)
    panel.setHidesOnDeactivate_(False)
    panel.setReleasedWhenClosed_(False)
    panel.setCollectionBehavior_(dw.NSWindowCollectionBehaviorCanJoinAllSpaces
                                 | dw.NSWindowCollectionBehaviorFullScreenAuxiliary)
    panel.setMinSize_((340, 240))
    screen = NSScreen.mainScreen()
    if screen is not None:                      # the first time: upper middle of the screen
        v = screen.visibleFrame()
        panel.setFrameOrigin_((v.origin.x + (v.size.width - W) / 2,
                               v.origin.y + (v.size.height - H) * 0.7))
    if FRAME_NAME:
        panel.setFrameAutosaveName_(FRAME_NAME)
    ctl = _SoundController.alloc().init()
    panel.setDelegate_(ctl)

    content = panel.contentRectForFrameRect_(panel.frame()).size
    w, h = panel.frame().size.width, max(content.height, panel.frame().size.height)
    bg = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
    bg.setMaterial_(dw.NSVisualEffectMaterialHUDWindow)
    bg.setBlendingMode_(dw.NSVisualEffectBlendingModeBehindWindow)
    bg.setState_(dw.NSVisualEffectStateActive)
    panel.setContentView_(bg)
    h = bg.frame().size.height
    wide, up = dw.NSViewWidthSizable, dw.NSViewMinYMargin

    search = _SoundSearch.alloc().initWithFrame_(NSMakeRect(dw.PAD - 6, h - 60, w - 2 * dw.PAD + 12, 26))
    search.setPlaceholderString_(PLACEHOLDER)
    search.setAutoresizingMask_(wide | up)
    search.ctl = ctl
    search.setDelegate_(ctl)
    search.setTarget_(ctl)
    search.setAction_("searched:")
    bg.addSubview_(search)
    status = dw._text("", NSMakeRect(dw.PAD, h - TOP - 6, w - 2 * dw.PAD - 96, 16), size=11,
                      color=NSColor.secondaryLabelColor())
    status.setAutoresizingMask_(wide | up)
    bg.addSubview_(status)
    importer = NSButton.buttonWithTitle_target_action_("Import ⌘↩", ctl, "import:")
    importer.setControlSize_(dw.NSControlSizeSmall)
    importer.setFont_(NSFont.systemFontOfSize_(11))
    importer.setFrame_(NSMakeRect(w - dw.PAD - 90, h - TOP - 9, 90, 22))
    importer.setAutoresizingMask_(dw.NSViewMinXMargin | up)
    importer.setHidden_(True)
    bg.addSubview_(importer)
    foot = dw._text("", NSMakeRect(dw.PAD, 8, w - 2 * dw.PAD, 16), size=11,
                    color=NSColor.tertiaryLabelColor())
    foot.setAutoresizingMask_(wide)
    bg.addSubview_(foot)
    scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, FOOT, w, h - TOP - 10 - FOOT))
    scroll.setHasVerticalScroller_(True)
    scroll.setAutohidesScrollers_(True)
    scroll.setDrawsBackground_(False)
    scroll.contentView().setDrawsBackground_(False)
    scroll.setAutoresizingMask_(wide | dw.NSViewHeightSizable)
    view = _SoundList.alloc().initWithFrame_(NSMakeRect(0, 0, w, 10))
    view.ctl = ctl
    scroll.setDocumentView_(view)
    bg.addSubview_(scroll)
    ctl.panel, ctl.search, ctl.status, ctl.foot, ctl.view, ctl.importer = panel, search, status, foot, view, importer
    _state["panel"], _state["ctl"] = panel, ctl


def show(name=None, cpr=None, track=None, visible=True):
    """Open it (name, cpr: the project Cubase shows, whose film comes first; track: the track
    selected there). A newly selected track is searched for; otherwise the last search is still
    there. Either way it's selected, so typing replaces it."""
    if _state["panel"] is None:
        _build()
    panel, ctl = _state["panel"], _state["ctl"]
    ctl.opened(name, cpr, track)
    if visible:
        panel.makeKeyAndOrderFront_(None)
        panel.orderFrontRegardless()
        ctl.watch_clicks()
    panel.makeFirstResponder_(ctl.search)
    ctl.search.selectText_(None)
    return ctl


def toggle(name=None, cpr=None, track=None):
    """The shortcut: open it, or close it if it's the window being typed in."""
    p = _state["panel"]
    if p is not None and p.isVisible() and p.isKeyWindow():
        p.close()
    else:
        show(name, cpr, track)
