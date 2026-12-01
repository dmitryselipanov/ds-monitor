"""Settings › Keyboard shortcuts: one row per action with its shortcut, Change (then press the
keys; Esc cancels) and Off. A shortcut Cubase or Keyboard Maestro already uses is named in
orange under it, so it can be changed before it gets in the way. Main thread only.
"""

import objc
from AppKit import NSButton, NSColor, NSEvent, NSMakeRect, NSPanel, NSVisualEffectView
from Foundation import NSObject

import data_window as dw
import shortcuts

W, ROW_H, TOP = 460, 52, 64
_state = {"panel": None}
FLAG_SHIFT, FLAG_CONTROL, FLAG_OPTION, FLAG_COMMAND = 1 << 17, 1 << 18, 1 << 19, 1 << 20
KEY_ESC = 53


class _SettingsController(NSObject):
    def initWithApply_(self, apply):
        self = objc.super(_SettingsController, self).init()
        if self is None:
            return None
        self.apply = apply              # apply(mapping or None): register shortcuts (None: pause)
        self.rows = {}                  # action → (shortcut label, warning label, change button)
        self.recording = None
        self.monitor = None
        return self

    @objc.python_method
    def show_row(self, action):
        current = shortcuts.load()
        lab, warn, btn = self.rows[action]
        lab.setStringValue_(shortcuts.label(current[action]) or "Off")
        others = {a: s for a, s in current.items() if a != action}
        hits = shortcuts.clashes(current[action], others)
        warn.setStringValue_(("Also used by " + "; ".join(hits)) if hits else "")
        btn.setTitle_("Change")

    def change_(self, sender):
        action = list(shortcuts.ACTIONS)[sender.tag()]
        self.stop_recording()
        self.recording = action
        sender.setTitle_("Press keys…")
        self.rows[action][1].setStringValue_("Press the new shortcut, or Esc to cancel")
        self.apply(None)                # so pressing a current shortcut is recorded, not run

        def handler(event):
            if self.recording is None:
                return event
            if event.keyCode() == KEY_ESC:
                self.stop_recording()
                return None
            flags = event.modifierFlags()
            mods = [m for m, bit in (("ctrl", FLAG_CONTROL), ("alt", FLAG_OPTION),
                                     ("shift", FLAG_SHIFT), ("cmd", FLAG_COMMAND)) if flags & bit]
            key = shortcuts.NAMES.get(event.keyCode())
            text = "+".join(mods + [key]) if key else ""
            if not shortcuts.parse(text):
                self.rows[self.recording][1].setStringValue_(
                    "Use a letter, number or F-key with ⌃, ⌥, ⇧ or ⌘ (F-keys can go alone)")
                return None
            shortcuts.save(self.recording, text)
            self.stop_recording()
            return None

        self.monitor = NSEvent.addLocalMonitorForEventsMatchingMask_handler_(1 << 10, handler)

    def off_(self, sender):
        action = list(shortcuts.ACTIONS)[sender.tag()]
        self.stop_recording()
        shortcuts.save(action, "")
        self.show_row(action)
        self.apply(shortcuts.load())

    def defaults_(self, sender):
        self.stop_recording()
        for action, (_, default) in shortcuts.ACTIONS.items():
            shortcuts.save(action, default)
            self.show_row(action)
        self.apply(shortcuts.load())

    @objc.python_method
    def stop_recording(self):
        if self.monitor is not None:
            NSEvent.removeMonitor_(self.monitor)
            self.monitor = None
        if self.recording:
            action, self.recording = self.recording, None
            self.show_row(action)
            self.apply(shortcuts.load())

    def windowWillClose_(self, note):
        self.stop_recording()
        _state["panel"] = None


def show(apply):
    """apply(mapping or None) registers the shortcuts again (None: none for now)."""
    if _state["panel"] is not None:
        _state["panel"].makeKeyAndOrderFront_(None)
        return
    n = len(shortcuts.ACTIONS)
    h = TOP + n * ROW_H + 56
    style = (dw.NSWindowStyleMaskTitled | dw.NSWindowStyleMaskClosable
             | dw.NSWindowStyleMaskFullSizeContentView)
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(200, 300, W, h), style, dw.NSBackingStoreBuffered, False)
    panel.setTitle_("DS Monitor shortcuts")
    panel.setTitleVisibility_(dw.NSWindowTitleHidden)
    panel.setTitlebarAppearsTransparent_(True)
    panel.setMovableByWindowBackground_(True)
    panel.setLevel_(dw.NSFloatingWindowLevel)
    panel.setReleasedWhenClosed_(False)
    ctl = _SettingsController.alloc().initWithApply_(apply)
    panel.setDelegate_(ctl)
    bg = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, W, h))
    bg.setMaterial_(dw.NSVisualEffectMaterialHUDWindow)
    bg.setBlendingMode_(dw.NSVisualEffectBlendingModeBehindWindow)
    bg.setState_(dw.NSVisualEffectStateActive)
    panel.setContentView_(bg)
    pad = dw.PAD
    bg.addSubview_(dw._text("Keyboard shortcuts", NSMakeRect(pad, h - 52, W - 2 * pad, 24),
                            size=18, weight=dw.NSFontWeightBold))
    for i, (action, (title, _)) in enumerate(shortcuts.ACTIONS.items()):
        y = h - TOP - (i + 1) * ROW_H + 8
        bg.addSubview_(dw._text(title, NSMakeRect(pad, y + 20, 200, 18), size=13,
                                weight=dw.NSFontWeightMedium))
        lab = dw._text("", NSMakeRect(pad + 210, y + 20, 70, 18), size=13)
        lab.setFont_(dw.NSFont.systemFontOfSize_weight_(14, dw.NSFontWeightMedium))
        warn = dw._text("", NSMakeRect(pad, y + 2, W - 2 * pad, 16), size=11,
                        color=NSColor.systemOrangeColor())
        change = NSButton.buttonWithTitle_target_action_("Change", ctl, "change:")
        change.setTag_(i)
        change.setFrame_(NSMakeRect(W - pad - 150, y + 16, 96, 26))
        off = NSButton.buttonWithTitle_target_action_("Off", ctl, "off:")
        off.setTag_(i)
        off.setFrame_(NSMakeRect(W - pad - 50, y + 16, 50, 26))
        for v in (lab, warn, change, off):
            bg.addSubview_(v)
        ctl.rows[action] = (lab, warn, change)
        ctl.show_row(action)
    reset = NSButton.buttonWithTitle_target_action_("Use defaults", ctl, "defaults:")
    reset.setFrame_(NSMakeRect(pad, 14, 120, 26))
    bg.addSubview_(reset)
    bg.addSubview_(dw._text("Stored in ~/.ds-monitor-config.json", NSMakeRect(pad + 132, 18, 260, 16),
                            size=11, color=NSColor.tertiaryLabelColor()))
    _state["panel"] = panel
    panel.makeKeyAndOrderFront_(None)
    dw.NSApp.activateIgnoringOtherApps_(True)
