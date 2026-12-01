"""The DS Monitor palette: a small panel that floats above Cubase with the open project, how
long ago it was saved, its routing state, buttons for the main actions and the last thing
DS Monitor did. Shown or hidden from the menu, a shortcut or MetaGrid. Main thread only.
"""

import objc
from AppKit import (NSApp, NSButton, NSColor, NSFont, NSImage, NSMakeRect, NSPanel,
                    NSVisualEffectView)
from Foundation import NSObject

import data_window as dw

W, H = 300, 150
_state = {"panel": None, "ctl": None}
BUTTONS = [("sort", "Sort", "folder.badge.gearshape"), ("data", "With data", "checklist"),
           ("routing", "Routing", "arrow.triangle.branch")]


class _PaletteController(NSObject):
    def initWithRun_(self, run):
        self = objc.super(_PaletteController, self).init()
        if self is None:
            return None
        self.run = run
        self.title = self.sub = self.badge = self.last = None
        return self

    def press_(self, sender):
        self.run(BUTTONS[sender.tag()][0])

    def windowWillClose_(self, note):
        _state["panel"] = None


def _badge_colors(kind):
    if kind == "ok":
        return NSColor.systemGreenColor()
    if kind in ("issues", "error"):
        return NSColor.systemOrangeColor()
    return NSColor.secondaryLabelColor()


def visible() -> bool:
    p = _state["panel"]
    return bool(p and p.isVisible())


def toggle(run, info):
    if visible():
        _state["panel"].close()
    else:
        show(run, info)


def show(run, info):
    if visible():
        _state["panel"].orderFrontRegardless()
        return
    style = (dw.NSWindowStyleMaskTitled | dw.NSWindowStyleMaskClosable
             | dw.NSWindowStyleMaskFullSizeContentView)
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(120, 400, W, H), style, dw.NSBackingStoreBuffered, False)
    panel.setTitle_("DS Monitor")
    panel.setTitleVisibility_(dw.NSWindowTitleHidden)
    panel.setTitlebarAppearsTransparent_(True)
    panel.setMovableByWindowBackground_(True)
    panel.setLevel_(dw.NSFloatingWindowLevel)
    panel.setFloatingPanel_(True)
    panel.setHidesOnDeactivate_(False)
    panel.setBecomesKeyOnlyIfNeeded_(True)       # clicking a button doesn't take Cubase's keys
    panel.setReleasedWhenClosed_(False)
    panel.setCollectionBehavior_(dw.NSWindowCollectionBehaviorCanJoinAllSpaces
                                 | dw.NSWindowCollectionBehaviorFullScreenAuxiliary)
    panel.setFrameAutosaveName_("DSMonitorPalette")
    ctl = _PaletteController.alloc().initWithRun_(run)
    panel.setDelegate_(ctl)

    bg = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, W, H))
    bg.setMaterial_(dw.NSVisualEffectMaterialHUDWindow)
    bg.setBlendingMode_(dw.NSVisualEffectBlendingModeBehindWindow)
    bg.setState_(dw.NSVisualEffectStateActive)
    panel.setContentView_(bg)
    pad = 16
    ctl.title = dw._text("", NSMakeRect(pad, H - 52, W - 2 * pad - 90, 22), size=15,
                         weight=dw.NSFontWeightBold)
    ctl.badge = dw._text("", NSMakeRect(W - pad - 100, H - 50, 100, 16), size=11,
                         weight=dw.NSFontWeightMedium, right=True)
    ctl.sub = dw._text("", NSMakeRect(pad, H - 70, W - 2 * pad, 16), size=12,
                       color=NSColor.secondaryLabelColor())
    for v in (ctl.title, ctl.badge, ctl.sub):
        bg.addSubview_(v)
    bw = (W - 2 * pad - 16) / 3
    for i, (action, label, symbol) in enumerate(BUTTONS):
        b = NSButton.buttonWithTitle_target_action_(label, ctl, "press:")
        b.setTag_(i)
        b.setFrame_(NSMakeRect(pad + i * (bw + 8), 36, bw, 34))
        b.setBezelStyle_(12)                       # regular square: room for icon and text
        b.setFont_(NSFont.systemFontOfSize_(11))
        img = NSImage.imageWithSystemSymbolName_accessibilityDescription_(symbol, label) \
            if hasattr(NSImage, "imageWithSystemSymbolName_accessibilityDescription_") else None
        if img is not None:
            b.setImage_(img)
            b.setImagePosition_(2)                 # image left of the title
        bg.addSubview_(b)
    ctl.last = dw._text("", NSMakeRect(pad, 10, W - 2 * pad, 16), size=11,
                        color=NSColor.tertiaryLabelColor())
    bg.addSubview_(ctl.last)
    _state["panel"], _state["ctl"] = panel, ctl
    refresh(info)
    panel.orderFrontRegardless()


def refresh(info):
    """info: {"project", "saved", "routing": (text, kind), "last"} (see monitor.status_info)."""
    ctl = _state["ctl"]
    if not visible() or ctl is None:
        return
    ctl.title.setStringValue_(info.get("project") or "No project open")
    ctl.sub.setStringValue_(info.get("saved") or "Open a project in Cubase")
    text, kind = info.get("routing") or ("", "")
    ctl.badge.setStringValue_(text)
    ctl.badge.setTextColor_(_badge_colors(kind))
    ctl.last.setStringValue_(info.get("last") or "")
