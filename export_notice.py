"""The notice that a stem export has finished: a small panel at the top right with the cue's name
and an Open in QC button. Nothing opens until the button is pressed. It stays until then, or until
Dismiss; a newer export takes its place. Main thread only.

Its own panel, because DS Monitor's Mac notifications (osascript) can't have buttons.
"""

import objc
from AppKit import NSButton, NSColor, NSMakeRect, NSPanel, NSScreen, NSVisualEffectView
from Foundation import NSObject

import data_window as dw

W, H, PAD, GAP = 340, 104, 16, 12
NONACTIVATING = 1 << 7          # NSWindowStyleMaskNonactivatingPanel: a click leaves Cubase in front
_state = {"panel": None, "ctl": None}


class _ExportNoticeController(NSObject):
    def initWithOpen_(self, open_):
        self = objc.super(_ExportNoticeController, self).init()
        if self is None:
            return None
        self.open = open_
        return self

    def openInQC_(self, sender):
        close()
        self.open()

    def dismiss_(self, sender):
        close()


def close():
    panel, _state["panel"], _state["ctl"] = _state["panel"], None, None
    if panel is not None:
        panel.close()


def show(name: str, text: str, open_, visible=True):
    """open_() runs when Open in QC is pressed. visible=False builds it for the tests."""
    close()
    f = NSScreen.mainScreen().visibleFrame() if NSScreen.mainScreen() else NSMakeRect(0, 0, 1440, 900)
    frame = NSMakeRect(f.origin.x + f.size.width - W - GAP, f.origin.y + f.size.height - H - GAP, W, H)
    style = dw.NSWindowStyleMaskTitled | dw.NSWindowStyleMaskFullSizeContentView | NONACTIVATING
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        frame, style, dw.NSBackingStoreBuffered, False)
    panel.setTitle_("Export finished")
    panel.setTitleVisibility_(dw.NSWindowTitleHidden)
    panel.setTitlebarAppearsTransparent_(True)
    panel.setMovableByWindowBackground_(True)
    panel.setLevel_(dw.NSFloatingWindowLevel)
    panel.setFloatingPanel_(True)
    panel.setHidesOnDeactivate_(False)
    panel.setBecomesKeyOnlyIfNeeded_(True)
    panel.setReleasedWhenClosed_(False)
    panel.setCollectionBehavior_(dw.NSWindowCollectionBehaviorCanJoinAllSpaces
                                 | dw.NSWindowCollectionBehaviorFullScreenAuxiliary)
    ctl = _ExportNoticeController.alloc().initWithOpen_(open_)
    bg = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, W, H))
    bg.setMaterial_(dw.NSVisualEffectMaterialHUDWindow)
    bg.setBlendingMode_(dw.NSVisualEffectBlendingModeBehindWindow)
    bg.setState_(dw.NSVisualEffectStateActive)
    panel.setContentView_(bg)
    ctl.title = dw._text(name, NSMakeRect(PAD, H - 34, W - 2 * PAD, 20), size=14, weight=dw.NSFontWeightSemibold)
    ctl.sub = dw._text(text, NSMakeRect(PAD, H - 53, W - 2 * PAD, 16), size=12, color=NSColor.secondaryLabelColor())
    ctl.button = NSButton.buttonWithTitle_target_action_("Open in QC", ctl, "openInQC:")
    ctl.button.setFrame_(NSMakeRect(W - PAD - 110, 12, 110, 28))
    ctl.later = NSButton.buttonWithTitle_target_action_("Dismiss", ctl, "dismiss:")
    ctl.later.setFrame_(NSMakeRect(W - PAD - 110 - 8 - 84, 12, 84, 28))
    for v in (ctl.title, ctl.sub, ctl.button, ctl.later):
        bg.addSubview_(v)
    _state["panel"], _state["ctl"] = panel, ctl
    if visible:
        panel.orderFrontRegardless()
    return ctl
