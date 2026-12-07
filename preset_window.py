"""The track preset prompt: where a just-saved preset goes (Project or Developer, which folder) and
its MediaBay tags. Save (Return) writes the tags and files it; Skip (Esc) or closing writes only
what's certain (see preset_watch). Main thread only.

Shown by monitor.py for preset_watch.PresetWatcher: show(model, done) with done(result or None),
result = {"kind": "project"|"developer", "folder": str, "fields": {key in trackpreset.FIELDS: str}}.
"""

import objc
from AppKit import (NSApp, NSButton, NSColor, NSComboBox, NSMakeRect, NSPanel, NSPopUpButton,
                    NSScreen, NSTextField, NSVisualEffectView)
from Foundation import NSObject

import data_window as dw

W = 500
ROW = 30
LABEL_W = 104
log = lambda msg: None      # monitor.py sets this to its log()
_open = []

# (key, label, field name for suggestions); rating and comment are handled on their own
TAG_ROWS = [
    ("project", "Project", "MediaProjectName"),
    ("cue", "Cue", "MediaTrackTitle"),
    ("category", "Category", "MusicalCategory"),
    ("subcategory", "Sub Category", "MusicalInstrument"),
    ("style", "Style", "MusicalStyle"),
    ("substyle", "Sub Style", "MusicalSubStyle"),
    ("character", "Character", "MusicalProperties"),
    ("comment", "Comment", None),
]
SUB_OF = {"subcategory": "category", "substyle": "style"}   # "Synth Pad|Motion" under "Synth Pad"


def _combo(frame, items, value, editable=True):
    c = NSComboBox.alloc().initWithFrame_(frame)
    c.setCompletes_(True)
    c.setNumberOfVisibleItems_(14)
    c.setEditable_(editable)
    if items:
        c.addItemsWithObjectValues_(list(items))
    c.setStringValue_(value or "")
    return c


def _field(frame, value):
    f = NSTextField.alloc().initWithFrame_(frame)
    f.setStringValue_(value or "")
    return f


class _PromptController(NSObject):
    def initWithModel_done_(self, model, done):
        self = objc.super(_PromptController, self).init()
        if self is None:
            return None
        self.model = model
        self.done = done
        self.answered = False
        self.panel = None
        self.inputs = {}            # key → NSComboBox / NSTextField
        self.kind_buttons = {}      # "project"/"developer" → radio button
        self.folder = None          # NSComboBox of folders (loose presets only)
        self.rating = None
        self.where = None           # "Goes to …" line
        self.kind = model["kind"]
        return self

    # ── Project / Developer and the folder ──
    def kindChanged_(self, sender):
        self.kind = "project" if sender is self.kind_buttons.get("project") else "developer"
        m = self.model
        items = m["projects"] if self.kind == "project" else m["developers"]
        self.folder.removeAllItems()
        if items:
            self.folder.addItemsWithObjectValues_(list(items))
        default = (m.get("ctx_folder") if self.kind == "project" else None) or ""
        if self.kind == m["kind"] and m.get("folder"):
            default = m["folder"]
        self.folder.setStringValue_(default)
        self.folder_changed()

    def comboBoxSelectionDidChange_(self, note):
        box = note.object()
        value = box.objectValueOfSelectedItem()
        if value is not None:
            box.setStringValue_(value)
        if box is self.folder:
            self.folder_changed()
        elif box is self.inputs.get("category"):
            self.sub_items("subcategory")
        elif box is self.inputs.get("style"):
            self.sub_items("substyle")

    def controlTextDidEndEditing_(self, note):
        box = note.object()
        if box is self.folder:
            self.folder_changed()
        elif box is self.inputs.get("category"):
            self.sub_items("subcategory")
        elif box is self.inputs.get("style"):
            self.sub_items("substyle")

    @objc.python_method
    def folder_changed(self):
        m = self.model
        folder = str(self.folder.stringValue()).strip() if self.folder else (m.get("folder") or "")
        project = self.kind == "project"
        for key in ("project", "cue"):
            self.inputs[key].setEnabled_(project)
        if project and folder:
            self.inputs["project"].setStringValue_(m["project_names"].get(folder, folder))
            cue = m.get("ctx_cue") if folder == m.get("ctx_folder") else ""
            current = str(self.inputs["cue"].stringValue())
            if cue or current == (m.get("ctx_cue") or ""):
                self.inputs["cue"].setStringValue_(cue or "")
        elif not project:
            self.inputs["project"].setStringValue_("")
            self.inputs["cue"].setStringValue_("")
        self.show_where(folder)

    @objc.python_method
    def show_where(self, folder):
        m = self.model
        if not self.where:
            return
        if m["fixed"]:
            text = f"In {m['type']} › {'PROJECTS' if m['kind'] == 'project' else 'DEVELOPERS'} › {m['folder']}"
        elif not folder:
            text = "Pick or type a folder — or Skip to leave it where Cubase saved it"
        else:
            level = "PROJECTS" if self.kind == "project" else "DEVELOPERS"
            known = m["projects"] if self.kind == "project" else m["developers"]
            new = "" if folder in known and folder != m.get("new_project") else "  (new folder)"
            text = f"Goes to {m['type']} › {level} › {folder}{new}"
        self.where.setStringValue_(text)

    @objc.python_method
    def sub_items(self, key):
        parent = str(self.inputs[SUB_OF[key]].stringValue()).strip()
        field = dict((k, f) for k, _, f in TAG_ROWS)[key]
        values = self.model["vocab"].get(field, [])
        box = self.inputs[key]
        box.removeAllItems()
        chosen = [v for v in values if not parent or v.startswith(parent + "|")]
        if chosen:
            box.addItemsWithObjectValues_(chosen)
        current = str(box.stringValue())
        if parent and current and not current.startswith(parent + "|"):
            box.setStringValue_("")

    # ── Save / Skip ──
    def save_(self, sender):
        fields = {k: str(v.stringValue()).strip() for k, v in self.inputs.items()}
        fields["author"] = self.model["fields"].get("author", "")
        title = str(self.rating.titleOfSelectedItem() or "")
        fields["rating"] = title if title.isdigit() else ""
        result = {"kind": self.kind, "fields": fields,
                  "folder": str(self.folder.stringValue()).strip() if self.folder else self.model.get("folder")}
        if not self.model["fixed"] and not result["folder"]:
            self.where.setTextColor_(NSColor.systemOrangeColor())
            return
        self.finish(result)

    def skip_(self, sender):
        self.finish(None)

    @objc.python_method
    def finish(self, result):
        if self.answered:
            return
        self.answered = True
        try:
            self.done(result)
        except Exception as e:
            log(f"[presets] answer failed: {e}")
        if self.panel is not None:
            self.panel.close()
        try:
            dw._hand_to_cubase()
        except Exception:
            pass

    def windowWillClose_(self, note):
        if not self.answered:
            self.answered = True
            try:
                self.done(None)
            except Exception as e:
                log(f"[presets] answer failed: {e}")
        if _open and _open[0][1] is self:
            _open.pop(0)


def show(model, done):
    """One prompt at a time (preset_watch queues the rest)."""
    m = model
    pad = dw.PAD
    top_h = 86 + (ROW if not m["fixed"] else 0) + 26
    rows = len(TAG_ROWS) + 1          # + Rating
    h = top_h + rows * ROW + 64
    style = (dw.NSWindowStyleMaskTitled | dw.NSWindowStyleMaskClosable
             | dw.NSWindowStyleMaskFullSizeContentView)
    frame = NSScreen.mainScreen().visibleFrame()
    x = frame.origin.x + (frame.size.width - W) / 2
    y = frame.origin.y + (frame.size.height - h) / 2 + 80
    panel = NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        NSMakeRect(x, y, W, h), style, dw.NSBackingStoreBuffered, False)
    panel.setTitle_("Track preset")
    panel.setTitleVisibility_(dw.NSWindowTitleHidden)
    panel.setTitlebarAppearsTransparent_(True)
    panel.setMovableByWindowBackground_(True)
    panel.setLevel_(dw.NSFloatingWindowLevel)
    panel.setReleasedWhenClosed_(False)
    panel.setHidesOnDeactivate_(False)      # stays up when Cubase is clicked (panels hide by default)
    ctl = _PromptController.alloc().initWithModel_done_(m, done)
    ctl.panel = panel
    panel.setDelegate_(ctl)
    bg = NSVisualEffectView.alloc().initWithFrame_(NSMakeRect(0, 0, W, h))
    bg.setMaterial_(dw.NSVisualEffectMaterialHUDWindow)
    bg.setBlendingMode_(dw.NSVisualEffectBlendingModeBehindWindow)
    bg.setState_(dw.NSVisualEffectStateActive)
    panel.setContentView_(bg)

    y = h - 52
    bg.addSubview_(dw._text(m["name"], NSMakeRect(pad, y, W - 2 * pad, 24), size=18,
                            weight=dw.NSFontWeightBold))
    y -= 20
    detail = " · ".join(filter(None, [m["type"] + " track", m.get("instrument"),
                                      ", ".join(m["effects"][:4]) + (" …" if len(m["effects"]) > 4 else "")]))
    bg.addSubview_(dw._text(detail, NSMakeRect(pad, y, W - 2 * pad, 16), size=12,
                            color=NSColor.secondaryLabelColor()))
    y -= 14
    fx = pad + LABEL_W
    fw = W - fx - pad

    if not m["fixed"]:
        y -= ROW
        bg.addSubview_(dw._text("Save under", NSMakeRect(pad, y + 4, LABEL_W, 18), size=13))
        for i, (kind, title) in enumerate((("project", "Project"), ("developer", "Developer"))):
            b = NSButton.radioButtonWithTitle_target_action_(title, ctl, "kindChanged:")
            b.setFrame_(NSMakeRect(fx + i * 96, y + 2, 92, 22))
            b.setState_(1 if m["kind"] == kind else 0)
            bg.addSubview_(b)
            ctl.kind_buttons[kind] = b
        items = m["projects"] if m["kind"] == "project" else m["developers"]
        ctl.folder = _combo(NSMakeRect(fx + 196, y, fw - 196, 26), items, m.get("folder"))
        ctl.folder.setDelegate_(ctl)
        ctl.folder.setPlaceholderString_("Folder (type a new one)")
        bg.addSubview_(ctl.folder)
    y -= 24
    ctl.where = dw._text("", NSMakeRect(pad, y, W - 2 * pad, 16), size=12,
                         color=NSColor.secondaryLabelColor())
    bg.addSubview_(ctl.where)
    y -= 8

    for key, label, field in TAG_ROWS:
        y -= ROW
        bg.addSubview_(dw._text(label, NSMakeRect(pad, y + 4, LABEL_W, 18), size=13))
        value = m["fields"].get(key)
        if field and key not in ("project", "cue"):
            box = _combo(NSMakeRect(fx, y, fw, 26), m["vocab"].get(field, []), value)
            box.setDelegate_(ctl)
        elif key == "project":
            box = _combo(NSMakeRect(fx, y, fw, 26), m["vocab"].get(field, []), value)
        else:
            box = _field(NSMakeRect(fx, y + 1, fw, 24), value)
        if key == "character":
            box.setPlaceholderString_("e.g. Dark|Pulsating")
        bg.addSubview_(box)
        ctl.inputs[key] = box
    for key in SUB_OF:
        current = str(ctl.inputs[key].stringValue())
        ctl.sub_items(key)
        ctl.inputs[key].setStringValue_(current)

    y -= ROW
    bg.addSubview_(dw._text("Rating", NSMakeRect(pad, y + 4, LABEL_W, 18), size=13))
    ctl.rating = NSPopUpButton.alloc().initWithFrame_pullsDown_(NSMakeRect(fx - 3, y, 90, 26), False)
    ctl.rating.addItemsWithTitles_(["–", "1", "2", "3", "4", "5"])
    r = m["fields"].get("rating")
    ctl.rating.selectItemWithTitle_(str(r) if r else "–")
    bg.addSubview_(ctl.rating)

    save = NSButton.buttonWithTitle_target_action_("Save", ctl, "save:")
    save.setKeyEquivalent_("\r")
    save.setFrame_(NSMakeRect(W - pad - 96, 16, 96, 28))
    skip = NSButton.buttonWithTitle_target_action_("Skip", ctl, "skip:")
    skip.setKeyEquivalent_("\x1b")
    skip.setFrame_(NSMakeRect(W - pad - 196, 16, 96, 28))
    bg.addSubview_(save)
    bg.addSubview_(skip)
    hint = "Skip writes Author" + (", Project and Cue" if m["fixed"] and m["kind"] == "project" else "") \
        + (" and leaves it where it is" if not m["fixed"] else "")
    bg.addSubview_(dw._text(hint, NSMakeRect(pad, 22, W - 2 * pad - 204, 16), size=11,
                            color=NSColor.tertiaryLabelColor()))

    ctl.folder_changed() if not m["fixed"] else ctl.show_where(m.get("folder"))
    if m["fixed"]:
        enabled = m["kind"] == "project"
        ctl.inputs["project"].setEnabled_(enabled)
        ctl.inputs["cue"].setEnabled_(enabled)
    # folder_changed() fills Project/Cue from the folder; keep what the model already had
    for key in ("project", "cue"):
        if m["fields"].get(key) and ctl.kind == "project":
            ctl.inputs[key].setStringValue_(m["fields"][key])

    _open.append((panel, ctl))
    panel.makeKeyAndOrderFront_(None)
    panel.makeFirstResponder_(ctl.inputs["category"])
    NSApp.activateIgnoringOtherApps_(True)
