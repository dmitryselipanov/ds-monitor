"""The Routing tab's group picker: a pop-up button that opens a list with a search box. Type a few
letters of the group or FX channel, ↑ ↓ to move, Return or a click to choose, Esc to leave it as it
was. With nothing typed the list stands at the group chosen now. Main thread only.
"""

import objc
from AppKit import (NSApp, NSBezierPath, NSColor, NSControlSizeSmall, NSFont, NSFontAttributeName,
                    NSMakeRect, NSMenuItem, NSPopover,
                    NSPopUpButton, NSScrollView, NSView, NSViewController)
from Foundation import NSIntersectsRect, NSObject, NSString

import data_window as dw
from group_search import matches, shorten
from sound_window import _draw

W, LIST_H, ROW, TOP, EDGE = 320, 312, 24, 44, 10
CHROME = 41                   # what a small pop-up button needs beside its text (arrows, edges)
TRANSIENT = 1                 # NSPopoverBehaviorTransient: a click elsewhere closes it
BELOW = 3                     # NSMaxYEdge: under the button (its view counts y downwards)

_open = {"popover": None, "ctl": None}       # kept, or it would be garbage-collected


class _GroupList(NSView):
    ctl = objc.ivar()

    def isFlipped(self):
        return True

    def acceptsFirstMouse_(self, event):
        return True

    def mouseDown_(self, event):
        self.ctl.click(self.convertPoint_fromView_(event.locationInWindow(), None).y)

    def drawRect_(self, dirty):
        w = self.bounds().size.width
        for i, name in enumerate(self.ctl.shown):
            y = i * ROW
            if not NSIntersectsRect(dirty, NSMakeRect(0, y, w, ROW)):
                continue
            if i == self.ctl.at:
                NSColor.colorWithWhite_alpha_(0.5, 0.35).set()
                NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(
                    NSMakeRect(EDGE - 4, y, w - 2 * EDGE + 8, ROW), 5, 5).fill()
            note = "suggested" if name == self.ctl.suggested else ""
            _draw(name, EDGE + 4, y + 4, w - 2 * EDGE - 8 - (66 if note else 0), 12)
            if note:
                _draw(note, w - EDGE - 70, y + 5, 66, 11, 0, NSColor.secondaryLabelColor(), right=True)
        if not self.ctl.shown:
            _draw("No group or FX channel with that name", EDGE + 4, 6, w - 2 * EDGE, 12, 0,
                  NSColor.secondaryLabelColor())


class _PickerController(NSObject):
    @objc.python_method
    def setup(self, names, now, suggested, done):
        """done: called with the name chosen."""
        self.names, self.suggested, self.done = names, suggested, done
        self.now, self.query = now, None
        self.shown, self.at = list(names), 0
        self.build()
        self.update()
        return self

    @objc.python_method
    def build(self):
        h = TOP + LIST_H
        self.root = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, W, h))
        self.search = dw._TrackSearch.alloc().initWithFrame_(NSMakeRect(EDGE, h - 36, W - 2 * EDGE, 26))
        self.search.setPlaceholderString_("Group or FX channel")
        self.search.setDelegate_(self)
        self.search.setTarget_(self)
        self.search.setAction_("searched:")
        self.root.addSubview_(self.search)
        scroll = NSScrollView.alloc().initWithFrame_(NSMakeRect(0, 4, W, LIST_H - 4))
        scroll.setHasVerticalScroller_(True)
        scroll.setAutohidesScrollers_(True)
        scroll.setDrawsBackground_(False)
        scroll.contentView().setDrawsBackground_(False)
        self.view = _GroupList.alloc().initWithFrame_(NSMakeRect(0, 0, W, 10))
        self.view.ctl = self
        scroll.setDocumentView_(self.view)
        self.root.addSubview_(scroll)

    @objc.python_method
    def update(self):
        query = str(self.search.stringValue())
        if query == self.query:
            return                    # the box sends its action again a moment after the last
        self.query = query            # letter: it mustn't undo a ↓ pressed since
        self.shown = matches(self.names, query)
        self.at = self.shown.index(self.now) if not query.strip() and self.now in self.shown else 0
        size = self.view.enclosingScrollView().contentSize()
        self.view.setFrameSize_((size.width, max(len(self.shown) * ROW + 4, size.height)))
        self.view.scrollPoint_((0, max(0, (self.at - 4) * ROW)))
        self.view.setNeedsDisplay_(True)

    @objc.python_method
    def move(self, step):
        if self.shown:
            self.at = max(0, min(len(self.shown) - 1, self.at + step))
            self.view.scrollRectToVisible_(NSMakeRect(0, self.at * ROW, 1, ROW))
            self.view.setNeedsDisplay_(True)

    @objc.python_method
    def click(self, y):
        i = int(y // ROW)
        if 0 <= i < len(self.shown):
            self.at = i
            self.choose()

    @objc.python_method
    def choose(self):
        if self.shown:
            name = self.shown[self.at]
            close()
            self.done(name)

    def searched_(self, sender):                    # the box's × button
        self.update()

    def controlTextDidChange_(self, note):
        self.update()

    def control_textView_doCommandBySelector_(self, control, text_view, command):
        c = str(command)
        steps = {"moveDown:": 1, "moveUp:": -1, "scrollPageDown:": 10, "pageDown:": 10,
                 "scrollPageUp:": -10, "pageUp:": -10}
        if c in steps:
            self.move(steps[c])
        elif c == "insertNewline:":
            self.choose()
        elif c == "cancelOperation:":
            close()
        else:
            return False
        return True


def close():
    p = _open["popover"]
    _open.update(popover=None, ctl=None)
    if p is not None:
        p.close()


class GroupButton(NSPopUpButton):
    """A pop-up button whose list is the search picker. It keeps NSPopUpButton's selected title,
    so what reads it doesn't change."""

    @objc.python_method
    def setup(self, title, names, picked, suggested=None, keep=True):
        """title: shown while nothing is chosen; picked: called with the group chosen; keep: show
        the choice on the button (False: it stays at `title`)."""
        self.names, self.picked, self.suggested, self.keep = names, picked, suggested, keep
        self.setControlSize_(NSControlSizeSmall)
        self.setFont_(NSFont.systemFontOfSize_(11))
        self.why = ""
        self.addItemWithTitle_(title)
        self.label(title)
        return self

    @objc.python_method
    def label(self, name):
        """Draw `name`, its middle cut when it's too long: the button itself cuts only the end. The
        selected title stays the whole name."""
        font = {NSFontAttributeName: self.font()}
        item = NSMenuItem.alloc().init()
        item.setTitle_(shorten(name, self.frame().size.width - CHROME,
                               lambda t: NSString.stringWithString_(t).sizeWithAttributes_(font).width))
        self.cell().setUsesItemFromMenu_(False)
        self.cell().setMenuItem_(item)

    @objc.python_method
    def explain(self, why):
        """The tooltip: the whole name chosen, then why it was suggested."""
        self.why = why
        name = str(self.titleOfSelectedItem() or "")
        self.setToolTip_("\n".join(t for t in (name, why if name == self.suggested or not self.suggested else "") if t))

    @objc.python_method
    def put(self, name):
        """Show `name` as the choice."""
        if self.indexOfItemWithTitle_(name) < 0:
            self.addItemWithTitle_(name)
        self.selectItemWithTitle_(name)
        self.label(name)
        self.explain(self.why)

    @objc.python_method
    def chose(self, name):
        if self.keep:
            self.put(name)
        self.picked(name)

    @objc.python_method
    def controller(self):
        return _PickerController.alloc().init().setup(
            self.names, str(self.titleOfSelectedItem() or ""), self.suggested, self.chose)

    def mouseDown_(self, event):
        if self.isEnabled():
            self.open_list()

    def performClick_(self, sender):
        if self.isEnabled():
            self.open_list()

    @objc.python_method
    def open_list(self):
        close()
        ctl = self.controller()
        holder = NSViewController.alloc().init()
        holder.setView_(ctl.root)
        pop = NSPopover.alloc().init()
        pop.setContentViewController_(holder)
        pop.setContentSize_(ctl.root.frame().size)
        pop.setBehavior_(TRANSIENT)
        pop.setAnimates_(False)
        _open.update(popover=pop, ctl=ctl)
        NSApp.activateIgnoringOtherApps_(True)       # the letters go here, not to Cubase
        self.window().makeKeyWindow()
        pop.showRelativeToRect_ofView_preferredEdge_(self.bounds(), self, BELOW)
        w = ctl.root.window()
        if w is not None:
            w.makeKeyWindow()
            w.makeFirstResponder_(ctl.search)
