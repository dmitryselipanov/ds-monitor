import base64
import json
import tempfile
import unittest
from pathlib import Path

from surface import import_metagrid as M, pages as P


def slot(x, y, w, h, inner):
    data = base64.b64encode(json.dumps({"index": "X", "frame": [[x, y], [w, h]]}).encode()).decode()
    return f'<slot id="s"><data>{data}</data><ogrid id="o">{inner}<targetapp name="Desktop"><icon/></targetapp></ogrid></slot>'


def midi(target, name):
    return f'<actionMidi target="{target}" commandName="{name}" msgType="176" channel="1"/>'


def esc(s):
    return s.replace("&", "&amp;").replace('"', "&quot;").replace("<", "&lt;")


def cmd(obj):
    return esc("§cmd." + json.dumps(obj))


def switch(text, off_actions, on_actions=None):
    def side(tag, acts, t=""):
        macro = f"<macro><action>{''.join(acts)}</action></macro>" if acts else ""
        return f'<{tag} text="{esc(t)}"><switcherext/>{macro}</{tag}>'
    return f'<switch viewType="4">{side("onswitch", on_actions)}{side("offswitch", off_actions, text)}</switch>'


KM = midi(8, cmd({"id": "A6F86AB6-0000", "name": "Nav: Projects", "target": 9}))
SC = midi(9, cmd({"id": "Convert To WAV", "name": "Convert To WAV", "target": 10}))
TILE = midi(0, cmd({"id": json.dumps({"executionType": "menu", "menuPath": ["Window", "Move & Resize", "Top Left"]}),
                    "name": "Tile Window Top Left", "target": 22}))
SCRIPT = midi(0, cmd({"id": json.dumps({"executionType": "appleScript", "menuPath": ['display dialog "hi"']}),
                      "name": "Hi", "target": 22}))
MENU = midi(10, esc(json.dumps({"Path": ["Tempo Track", "Project"], "Name": "Insert Tempo Event",
                                "ParentMenuApplicationName": "Cubase 14"})))
CUBASE = midi(1, "Zoom to Locators")

GRID = "".join([
    slot(0, 0, 12, 3, '<label text="N A V" width="3"/>'),
    slot(0, 3, 3, 3, switch("Projects", [KM])),
    slot(3, 3, 3, 3, switch("WAV", [SC])),
    slot(6, 3, 3, 3, switch("", [TILE])),                     # icon only: the command's name is the label
    slot(9, 3, 6, 3, switch("Hi", [SCRIPT])),
    slot(0, 6, 3, 3, switch("Typed", ['<actionshortcut symbolValue="1" functionKeyValue="768"/>',
                                      '<actiondelay delay="0.2"/>', '<actiontext>\nHalion   </actiontext>',
                                      '<actionmouse button="0"/>'])),
    slot(3, 6, 3, 3, switch("Menu", [MENU])),
    slot(6, 6, 3, 3, switch("Zoom", [CUBASE])),               # MIDI only: left out
    slot(9, 6, 3, 3, switch("Rec", [KM], [SC])),              # both sides: a toggle
    slot(0, 9, 3, 6, '<fader text="Vol"/>'),
])
BACKUP = f'''<?xml version="1.0" encoding="utf-8"?>
<metagrid version="2"><userspace name="Default User">
<profile supportedApp="0" name="Finder"><grid name="DS Finder">{GRID}</grid><grid name="Second">{slot(0, 0, 3, 3, switch("A", [KM]))}</grid></profile>
<profile supportedApp="0" name="Cubase"><grid name="Main">{slot(0, 0, 3, 3, switch("Zoom", [CUBASE]))}</grid></profile>
</userspace></metagrid>'''


class TestImport(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.backup = Path(self.tmp.name, "b.mbackup")
        self.backup.write_text(BACKUP)

    def tearDown(self):
        self.tmp.cleanup()

    def test_convert(self):
        res = M.convert(self.backup, ["finder", "Cubase"])
        self.assertEqual([r[0] for r in res], ["mg Finder DS Finder", "mg Finder Second"])   # Cubase: all MIDI
        pid, page, skipped = res[0]
        P.parse_page(page, pid)
        self.assertEqual(page["match"], {"app": "Finder"})
        self.assertNotIn("manual", page)
        self.assertTrue(res[1][1]["manual"])
        self.assertEqual(page["columns"], 5)
        items = page["items"]
        self.assertEqual(items[0], {"section": "NAV", "at": [1, 1], "span": 4})
        by = {i.get("label"): i for i in items if "label" in i}
        self.assertEqual(by["Projects"]["action"]["type"], "km")
        self.assertEqual(by["Projects"]["action"]["macro"], "A6F86AB6-0000")
        self.assertEqual(by["Projects"]["at"], [1, 2])
        self.assertEqual(by["WAV"]["action"], {"type": "shortcut", "name": "Convert To WAV"})
        self.assertEqual(by["Tile Window Top Left"]["action"], {"type": "menu", "path": ["Window", "Move & Resize", "Top Left"]})
        self.assertEqual(by["Hi"]["action"], {"type": "applescript", "script": 'display dialog "hi"'})
        self.assertEqual(by["Hi"]["span"], 2)
        self.assertEqual(by["Typed"]["action"]["steps"], [
            {"type": "keys", "keys": "cmd+shift+s"}, {"type": "pause", "seconds": 0.2},
            {"type": "text", "text": "Halion"}])
        self.assertEqual(by["Menu"]["action"], {"type": "menu", "path": ["Project", "Tempo Track", "Insert Tempo Event"],
                                                "app": "Cubase 14"})
        self.assertNotIn("Zoom", by)
        self.assertEqual(by["Rec"]["type"], "toggle")
        self.assertEqual(by["Rec"]["on"]["type"], "shortcut")
        self.assertEqual(skipped["Cubase command (MIDI)"], 1)
        self.assertEqual(skipped["fader (MIDI)"], 1)
        self.assertEqual(skipped["mouse action"], 1)

    def test_cli_writes_pages(self):
        out = Path(self.tmp.name, "pages")
        self.assertEqual(M.main([str(self.backup), "--profile", "Finder", "--out", str(out)]), 0)
        self.assertEqual(sorted(p.name for p in out.iterdir()), ["mg Finder DS Finder.json", "mg Finder Second.json"])
        loaded = P.load_all((out,))
        self.assertEqual(len(loaded), 2)
        self.assertEqual(M.main([str(self.backup), "--profile", "Nope", "--out", str(out)]), 1)


if __name__ == "__main__":
    unittest.main()
