"""Run Cubase commands from DS Monitor with MIDI, without keystrokes (idea from Studio Connect).

A Generic Remote device of its own (the file remote_xml() writes, imported once in Studio
Setup) listens on a MIDI port of its own ("IAC Driver DS Commands") and maps a few CCs to
Project Logical Editor presets. DS Monitor rewrites those presets' contents before running
them, so one CC can mean "open SYNTH PAD & LEAD" one moment and "open BAND" the next.

What it leaves alone, by design:
  - Key Commands, macros, MetaGrid and the other Generic Remote devices (nothing of them is
    read for writing or changed; this device has its own port, so its CCs can't reach them)
  - every preset that isn't one of the "DS Sort - …" presets below

Cubase lists preset files when it starts, so the presets must exist (install_presets) before
Cubase is opened once; after that only their contents change.
"""

import time
from pathlib import Path


import ple_binary as B

PRESET_DIR = Path.home() / "Documents/Steinberg/Cubase/User Presets/Project Logical Editor"
PORT = "DS Commands"           # IAC bus name (Audio MIDI Setup › IAC Driver)
CHANNEL = 15                   # MIDI channel 16 (0-based), used by none of the other remotes
PREFIX = "DS Sort - "

FOLD_ALL, SHOW, OPEN, SELECT = "Fold All", "Show", "Open", "Select"
COMMANDS = {FOLD_ALL: 1, SHOW: 2, OPEN: 3, SELECT: 4}      # preset → CC number

# Cubase commands of its own (not presets) on the same device: Edit Channel Settings opens the
# selected track's Channel Settings window without a keystroke, whatever window has the focus
# (routing_apply). Its category and name are read from Dmitry's Key Commands file: the command
# on ⌥E. Only read, never written (the vault's rule: never load or save Key Commands).
CHANNEL_SETTINGS = "Channel Settings"
SAVE = "Save"                  # File › Save (the command on ⌘S): Save & Rescan in the Sort tab
CUBASE_COMMANDS = {CHANNEL_SETTINGS: 5, SAVE: 6}
KEY_COMMANDS = Path.home() / "Library/Preferences/Cubase 15/Key Commands.xml"
CHANNEL_SETTINGS_KEYS = ("option+e", "alt+e")
CHANNEL_SETTINGS_NAME = "Edit Channel Settings"
SAVE_KEYS = ("cmd+s", "command+s", "⌘s")
SAVE_NAME = "Save"


def find_command(keys=CHANNEL_SETTINGS_KEYS, name=CHANNEL_SETTINGS_NAME,
                 path: Path = KEY_COMMANDS) -> tuple[str, str] | None:
    """(category, command) bound to one of `keys` in Cubase's Key Commands file, else the one
    called `name`; None if neither is there."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.parse(path).getroot()
    except (OSError, ET.ParseError):
        return None
    by_key = by_name = None
    for cat in root.iter("item"):
        cname = next((c.get("value") for c in cat if c.tag == "string" and c.get("name") == "Name"), None)
        cmds = next((c for c in cat if c.tag == "list" and c.get("name") == "Commands"), None)
        if cname is None or cmds is None:
            continue
        for cmd in cmds:
            n = next((c.get("value") for c in cmd if c.tag == "string" and c.get("name") == "Name"), None)
            ks = [c.get("value", "") for c in cmd if c.tag == "string" and c.get("name") == "Key"]
            for lst in (c for c in cmd if c.tag == "list" and c.get("name") == "Key"):
                ks += [i.get("value", "") for i in lst]
            if n and any(k.lower().replace(" ", "") in keys for k in ks):
                by_key = by_key or (cname, n)
            if n == name:
                by_name = by_name or (cname, n)
    return by_key or by_name

# Project Logical Editor codes, read from Cubase 15 presets (factory and Dmitry's own)
OPEN_FOLDER, VISIBILITY, SELECTION = 331, 343, 332      # track operation functions
TRACK_OP = 4012
EQUAL = 200
LEFT, RIGHT, AND, OR = 101, 102, 103, 104                # filter tokens
TRANSFORM, SELECT_PROCESS = 1, 6
OPEN_VALUE, COLLAPSE_VALUE = 0, 1                        # folder op: 2 would toggle
HIDE_VALUE, SHOW_VALUE = 0, 1

def preset_xml(binary: bytes) -> str:
    """A Project Logical Editor preset file. Cubase runs the binary part (ple_binary)."""
    return ('<?xml version="1.0" encoding="utf-8"?><Project_Logical_EditorPreset>'
            '<int name="Can Modify" value="1"/>'
            f'<bin name="Preset">{B.to_hex_block(binary)}</bin>'
            '</Project_Logical_EditorPreset>')


def _names(names):
    """( name = a OR name = b … ). No names: a name no track has."""
    names = list(dict.fromkeys(names)) or ["\u2063DS nothing\u2063"]
    out = [B.token(LEFT)]
    for i, n in enumerate(names):
        if i:
            out.append(B.token(OR))
        out.append(B.name_is(n))
    return out + [B.token(RIGHT)]


def _select_action():
    return B.Obj("leActionTargetTrackOp", ("u16", 0), ("u32", SELECTION), ("u32", TRACK_OP),
                 B.Obj("LeGenericOpValue", ("u32", 0)), B.Obj("UIntValue", ("u32", 0)))


GROUP_MEDIA, FX_MEDIA = 11, 12      # media types of group / FX channels (Dmitry's "Hide FX
                                    # Channels" preset is rebuilt byte for byte with 12)


def hide_inactive_filter():
    """( disabled OR group channel OR FX channel ) AND a track: Dmitry's "Hide_Unhide disabled
    tracks" preset's filter as it was until 2026-12-21, rebuilt byte for byte (test_ple_binary).
    Theirs hides disabled tracks only since then; Sort's ending hides the channels too."""
    mt = lambda v: B.condition("leMediaTypeTarget", 200, B.Obj("LeMediaTypeValue", ("u32", v)),
                               (0, 255, 0))
    return [B.token(LEFT), B.flags_are(8), B.token(OR), mt(GROUP_MEDIA), B.token(OR), mt(FX_MEDIA),
            B.token(RIGHT), B.token(AND), B.container_type_is(1)]


def binaries(open_names=(), show_names=(), select_names=(), hide_names=(), hide_media=None,
             hide_inactive=False, select_shows=None) -> dict[str, bytes]:
    """hide_names: the Show preset hides those tracks instead (same CC, so nothing new to set
    up in Cubase); Sort into Folders hides the other loose tracks while it moves one folder's.
    hide_media: it hides every channel of that media type (GROUP_MEDIA, FX_MEDIA).
    select_shows: the Select preset shows those tracks instead of selecting (Sort's last step:
    the folders shown again after the Show preset hid inactive tracks, both from one write, so
    no preset file changes while Cubase still has commands to run)."""
    every_track = [B.token(LEFT), B.container_type_is(0), B.token(RIGHT)]
    if hide_inactive:                   # the Show preset hides disabled tracks, groups and FX
        visibility = (B.track_op(VISIBILITY, HIDE_VALUE), hide_inactive_filter())
    elif hide_media is not None:        # the Show preset hides every channel of one media type
        visibility = (B.track_op(VISIBILITY, HIDE_VALUE), [B.media_type_is(hide_media)])
    elif hide_names:
        visibility = (B.track_op(VISIBILITY, HIDE_VALUE), _names(hide_names))
    else:
        visibility = (B.track_op(VISIBILITY, SHOW_VALUE), _names(show_names))
    return {
        FOLD_ALL: B.encode([B.track_op(OPEN_FOLDER, COLLAPSE_VALUE, value2=(0, 1, 0))],
                           every_track, TRANSFORM),
        OPEN: B.encode([B.track_op(OPEN_FOLDER, OPEN_VALUE, value2=(0, 1, 0))],
                       _names(open_names), TRANSFORM),
        SHOW: B.encode([visibility[0]], visibility[1], TRANSFORM),
        SELECT: (B.encode([B.track_op(VISIBILITY, SHOW_VALUE)], _names(select_shows), TRANSFORM)
                 if select_shows is not None else
                 B.encode([_select_action()], _names(select_names), SELECT_PROCESS)),
    }


def presets(**names) -> dict[str, str]:
    """{preset name: file contents} for the four DS Sort presets."""
    return {n: preset_xml(b) for n, b in binaries(**names).items()}


def preset_path(name: str, folder: Path = PRESET_DIR) -> Path:
    return folder / f"{PREFIX}{name}.xml"


def write_presets(folder: Path = PRESET_DIR, **names):
    """Write (only) the DS Sort presets."""
    for name, text in presets(**names).items():
        path = preset_path(name, folder)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(text, encoding="utf-8")
        tmp.replace(path)


def installed(folder: Path = PRESET_DIR) -> bool:
    return all(preset_path(n, folder).exists() for n in COMMANDS)


def remote_xml(channel_settings: tuple[str, str] | None = None,
               save: tuple[str, str] | None = None) -> str:
    """The Generic Remote file to import: one CC per DS Sort preset, channel 16, CC 5 for
    Edit Channel Settings and CC 6 for Save (each its (category, command), from find_command)."""
    from xml.sax.saxutils import escape
    cmds = [(n, cc, "Process Project Logical Editor", PREFIX + n) for n, cc in COMMANDS.items()]
    if channel_settings:
        cmds.append((CHANNEL_SETTINGS, CUBASE_COMMANDS[CHANNEL_SETTINGS], *channel_settings))
    if save:
        cmds.append((SAVE, CUBASE_COMMANDS[SAVE], *save))
    ctrls = "".join(f"<ctrl><name>{PREFIX}{n}</name><stat>176</stat><chan>{CHANNEL}</chan>"
                    f"<addr>{cc}</addr><max>127</max><flags>1</flags></ctrl>\n"
                    for n, cc, _, _ in cmds)
    entries = "".join(f'<entry ctrl="{PREFIX}{n}">\n<command><category>{escape(cat)}</category>'
                      f"<action>{escape(act)}</action><flags>1</flags></command>\n"
                      f"</entry>\n" for n, _, cat, act in cmds)
    return ('<?xml version="1.0" encoding="UTF-8"?>\n<remotedescription version="1.1">\n'
            f'<ctrltable name="Standard MIDI">\n{ctrls}</ctrltable>\n'
            f'<bank name="DS Monitor">\n{entries}</bank>\n</remotedescription>\n')


class Commands:
    """Sends the CCs on the DS Commands port."""

    def __init__(self):
        import rtmidi
        self.out = rtmidi.MidiOut()
        ports = self.out.get_ports()
        i = next((k for k, p in enumerate(ports) if p.endswith(PORT)), None)
        if i is None:
            raise RuntimeError(f'No MIDI port "{PORT}". Add it in Audio MIDI Setup › IAC Driver.')
        self.out.open_port(i)

    def run(self, name: str, wait: float = 0.6):
        cc = {**COMMANDS, **CUBASE_COMMANDS}[name]
        self.out.send_message([0xB0 | CHANNEL, cc, 127])
        if name not in CUBASE_COMMANDS:
            # the presets don't mind a release; a Cubase command that toggles (Edit Channel
            # Settings) takes the release as a second press and opens the window again
            time.sleep(0.02)
            self.out.send_message([0xB0 | CHANNEL, cc, 0])
        time.sleep(wait)               # Cubase applies remote commands with a short delay

    def close(self):
        self.out.close_port()


if __name__ == "__main__":
    import sys
    if "--install" in sys.argv:
        write_presets()
        print(f"Wrote {', '.join(PREFIX + n for n in COMMANDS)} in {PRESET_DIR}")
    found = find_command()
    save = find_command(SAVE_KEYS, SAVE_NAME)
    out = Path(__file__).with_name("DS Monitor Commands (Generic Remote).xml")
    out.write_text(remote_xml(found, save), encoding="utf-8")
    print(f"Generic Remote file: {out}")
    if found:
        print(f"CC 5 runs Cubase's \"{found[1]}\" ({found[0]}), the command on ⌥E.")
    else:
        print(f"Couldn't find the command on ⌥E in {KEY_COMMANDS}: CC 5 left out.")
    if save:
        print(f"CC 6 runs Cubase's \"{save[1]}\" ({save[0]}), the command on ⌘S.")
    else:
        print(f"Couldn't find Save in {KEY_COMMANDS}: CC 6 left out.")
