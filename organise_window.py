"""One floating panel with two tabs: Routing (Check Routing and Fix Outputs, routing_window)
and Sort (Sort into Folders, sort_window). Each tab is filled by its own module into a view of
its own; this module owns the window, the tab switch and the hand-over between them: after Fix
Outputs it moves to Sort, whose Rescan becomes Save & Rescan (Cubase's own Save over the DS
Commands remote, then the saved file read again). Main thread only.
"""

import objc
from AppKit import NSApp, NSMakeRect, NSPanel, NSScreen, NSSegmentedControl, NSView, NSVisualEffectView
from Foundation import NSObject

import data_window as dw

ROUTING, SORT = "Routing", "Sort"
TABS = (ROUTING, SORT)
WIDTH = 640
MIN_W = 600
SEG_W = 220
FRAME_NAME = "DSRoutingAndSort"     # the remembered window position (tests leave it alone)
keep_focus = False              # front() leaves the keyboard with Cubase (a cue just opened)
log = lambda msg: None          # monitor.py sets this to its log()

# the panel, its background, the tab switch, each tab's view and how tall it wants to be,
# the tab shown, the project shown, and Check Routing (for the Routing tab's buttons)
_state = {"panel": None, "bg": None, "seg": None, "ctl": None, "hosts": {}, "needed": {},
          "tab": ROUTING, "project": None, "recheck": None}


def badge(kind: str, n=None, ok=False) -> str:
    """The label of a tab: "Routing 5", "Routing ✓", "Sort 9", or the bare name."""
    if ok:
        return f"{kind}  ✓"
    return f"{kind}  {n}" if n else kind


class _RoutingSortController(NSObject):
    def init(self):
        self = objc.super(_RoutingSortController, self).init()
        return self

    def pickTab_(self, sender):
        select(TABS[sender.selectedSegment()])

    def windowWillClose_(self, note):
        import routing_window
        import sort_window
        routing_window._open.clear()
        sort_window._open.clear()
        _state.update(panel=None, bg=None, seg=None, ctl=None, hosts={}, needed={}, project=None)


def is_open() -> bool:
    return _state["panel"] is not None


def _panel():
    """The panel, made on first use (its place and size remembered across launches)."""
    if _state["panel"] is not None:
        return _state["panel"]
    style = (dw.NSWindowStyleMaskTitled | dw.NSWindowStyleMaskClosable
             | dw.NSWindowStyleMaskResizable | dw.NSWindowStyleMaskFullSizeContentView)
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(120, 200, WIDTH, 600), style, dw.NSBackingStoreBuffered, False)
    panel.setTitle_("Routing and Sort")
    panel.setTitleVisibility_(dw.NSWindowTitleHidden)
    panel.setTitlebarAppearsTransparent_(True)
    panel.setMovableByWindowBackground_(True)
    panel.setLevel_(dw.NSFloatingWindowLevel)
    panel.setFloatingPanel_(True)
    panel.setHidesOnDeactivate_(False)
    panel.setReleasedWhenClosed_(False)
    panel.setCollectionBehavior_(dw.NSWindowCollectionBehaviorCanJoinAllSpaces
                                 | dw.NSWindowCollectionBehaviorFullScreenAuxiliary)
    panel.setMinSize_((MIN_W, 260))
    panel.setFrameAutosaveName_(FRAME_NAME)
    ctl = _RoutingSortController.alloc().init()
    panel.setDelegate_(ctl)
    f = panel.frame()                     # room for the Fix Outputs column, whatever was saved
    if f.size.width < WIDTH:
        panel.setFrame_display_(NSMakeRect(f.origin.x, f.origin.y, WIDTH, f.size.height), False)
    content = panel.contentRectForFrameRect_(panel.frame())
    w, h = content.size.width, content.size.height
    bg = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, w, h))
    bg.setMaterial_(dw.NSVisualEffectMaterialHUDWindow)
    bg.setBlendingMode_(dw.NSVisualEffectBlendingModeBehindWindow)
    bg.setState_(dw.NSVisualEffectStateActive)
    panel.setContentView_(bg)
    # the tab switch, in the title bar's strip, centred
    seg = NSSegmentedControl.alloc().initWithFrame_(NSMakeRect((w - SEG_W) / 2, h - 26, SEG_W, 22))
    seg.setSegmentCount_(len(TABS))
    for i, t in enumerate(TABS):
        seg.setLabel_forSegment_(t, i)
        seg.setWidth_forSegment_(SEG_W / len(TABS) - 2, i)
    seg.setTarget_(ctl)
    seg.setAction_("pickTab:")
    seg.setAutoresizingMask_(dw.NSViewMinXMargin | 4 | dw.NSViewMinYMargin)   # 4: max x margin
    bg.addSubview_(seg)
    _state.update(panel=panel, bg=bg, seg=seg, ctl=ctl, hosts={}, needed={})
    return panel


def host(tab: str, project: str, needed: float):
    """A fresh view for `tab` (its old one goes), the size of the panel; needed: the height the
    tab's whole list wants. The panel grows to the tallest tab, up to the screen. Returns
    (panel, view, width, height)."""
    panel = _panel()
    if _state["project"] not in (None, project):      # another cue: the other tab is stale
        for t in TABS:
            if t != tab and t in _state["hosts"]:
                _state["hosts"].pop(t).removeFromSuperview()
                _state["needed"].pop(t, None)
                _clear(t)
                set_label(t, t)
    _state["project"] = project
    old = _state["hosts"].pop(tab, None)
    if old is not None:
        old.removeFromSuperview()
    _state["needed"][tab] = needed
    _fit(panel)
    bg = _state["bg"]
    b = bg.bounds()
    view = NSView.alloc().initWithFrame_(NSMakeRect(0, 0, b.size.width, b.size.height))
    view.setAutoresizingMask_(dw.NSViewWidthSizable | dw.NSViewHeightSizable)
    view.setHidden_(tab != _state["tab"])
    bg.addSubview_positioned_relativeTo_(view, -1, _state["seg"])    # below the tab switch
    _state["hosts"][tab] = view
    return panel, view, b.size.width, b.size.height


def _clear(tab):
    import routing_window
    import sort_window
    (routing_window if tab == ROUTING else sort_window)._open.clear()


def _fit(panel):
    """Tall enough for the tallest tab's whole list, up to the screen; top edge kept."""
    screen = panel.screen() or NSScreen.mainScreen()
    if screen is None:
        return
    vis, f = screen.visibleFrame(), panel.frame()
    title_bar = f.size.height - panel.contentRectForFrameRect_(f).size.height
    want = max(_state["needed"].values() or [300]) + title_bar
    hgt = min(max(want, f.size.height if len(_state["hosts"]) else 0), vis.size.height)
    top = min(f.origin.y + f.size.height, vis.origin.y + vis.size.height)
    wid = min(max(f.size.width, WIDTH), vis.size.width)
    x = min(f.origin.x, vis.origin.x + vis.size.width - wid)
    panel.setFrame_display_(NSMakeRect(x, max(vis.origin.y, top - hgt), wid, hgt), True)


def set_label(tab: str, text: str):
    seg = _state["seg"]
    if seg is not None:
        seg.setLabel_forSegment_(text, TABS.index(tab))


def select(tab: str):
    """Show `tab` and give its list the keys."""
    _state["tab"] = tab
    if _state["seg"] is not None:
        _state["seg"].setSelectedSegment_(TABS.index(tab))
    for t, v in _state["hosts"].items():
        v.setHidden_(t != tab)
    import routing_window
    import sort_window
    open_ = (routing_window if tab == ROUTING else sort_window)._open
    panel = _state["panel"]
    if open_ and panel is not None and getattr(open_[0][1], "view", None) is not None:
        panel.makeFirstResponder_(open_[0][1].view)


def front():
    panel = _state["panel"]
    if panel is not None and keep_focus:
        panel.orderFrontRegardless()
    elif panel is not None:
        NSApp.activateIgnoringOtherApps_(True)
        panel.makeKeyAndOrderFront_(None)


def close():
    if _state["panel"] is not None:
        _state["panel"].close()


def outputs_fixed(n: int):
    """After Fix Outputs changed some outputs: the Sort tab, asking for Save & Rescan (Sort
    plans from the saved file, which doesn't have the new outputs yet)."""
    if n <= 0:
        return
    import sort_window
    if sort_window._open:
        sort_window._open[0][1].outputs_changed(n)
        select(SORT)
