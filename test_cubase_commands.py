import tempfile
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

import cubase_commands as cc


def names_in(binary):
    """The track names a preset's filter compares with, in order."""
    import re
    return [m.group(1).decode() for m in re.finditer(rb"([^\x00]+)\x00\xef\xbb\xbf", binary)]


class PresetTests(unittest.TestCase):
    def test_open_filters_by_each_folder_name(self):
        b = cc.binaries(open_names=("SYNTHETICS & DESIGN", "SYNTH PAD & LEAD"))[cc.OPEN]
        self.assertEqual(names_in(b)[-2:], ["SYNTHETICS & DESIGN", "SYNTH PAD & LEAD"])
        self.assertEqual(b.count(b"leToken"), 1)               # its name written once
        self.assertIn((331).to_bytes(4, "little") + (4012).to_bytes(4, "little"), b)

    def test_matches_the_layout_cubase_writes(self):
        import ple_binary as B
        b = cc.binaries(select_names=["ABL PRINT A"])[cc.SELECT]
        sel = B.Obj("leActionTargetTrackOp", ("u16", 0), ("u32", 332), ("u32", 4012),
                    B.Obj("LeGenericOpValue", ("u32", 0)), B.Obj("UIntValue", ("u32", 0)))
        self.assertEqual(b, B.encode([sel], [B.token(101), B.name_is("ABL PRINT A"),
                                             B.token(102)], 6))

    def test_file_is_xml_with_the_binary_part(self):
        text = cc.presets(show_names=['Piano "H910" <1>'])[cc.SHOW]
        root = ET.fromstring(text)
        data = bytes.fromhex("".join(root.find("bin").text.split()))
        self.assertIn('Piano "H910" <1>', names_in(data))

    def test_writes_only_its_own_presets(self):
        with tempfile.TemporaryDirectory() as d:
            mine = Path(d) / "Hide FX Channels.xml"
            mine.write_text("keep")
            cc.write_presets(Path(d), open_names=["BAND"])
            self.assertEqual(mine.read_text(), "keep")
            self.assertEqual(sorted(p.name for p in Path(d).iterdir()),
                             ["DS Sort - Fold All.xml", "DS Sort - Open.xml", "DS Sort - Select.xml",
                              "DS Sort - Show.xml", "Hide FX Channels.xml"])
            self.assertTrue(cc.installed(Path(d)))


class RemoteTests(unittest.TestCase):
    def test_one_cc_per_preset_on_channel_16(self):
        root = ET.fromstring(cc.remote_xml())
        ctrls = root.findall("ctrltable/ctrl")
        self.assertEqual({c.find("chan").text for c in ctrls}, {"15"})
        self.assertEqual([c.find("addr").text for c in ctrls], ["1", "2", "3", "4"])
        actions = [e.find("command/action").text for e in root.findall("bank/entry")]
        self.assertEqual(actions, [cc.PREFIX + n for n in cc.COMMANDS])


class ChannelSettingsCommandTests(unittest.TestCase):
    XML = """<?xml version="1.0" encoding="utf-8"?>
<KeyCommands><list name="Categories" type="list">
 <item><string name="Name" value="Edit"/><list name="Commands" type="list">
  <item><string name="Name" value="Undo"/><string name="Key" value="Cmd+Z"/></item>
 </list></item>
 <item><string name="Name" value="Mixer"/><list name="Commands" type="list">
  <item><string name="Name" value="Edit Channel Settings"/><string name="Key" value="Option+E"/></item>
 </list></item>
</list></KeyCommands>"""

    def test_finds_the_command_on_option_e(self):
        import tempfile
        from pathlib import Path
        import cubase_commands as cc
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "Key Commands.xml"
            p.write_text(self.XML, encoding="utf-8")
            self.assertEqual(cc.find_command(path=p), ("Mixer", "Edit Channel Settings"))
            p.write_text(self.XML.replace("Option+E", "Cmd+K"), encoding="utf-8")
            self.assertEqual(cc.find_command(path=p), ("Mixer", "Edit Channel Settings"))   # by name
            self.assertIsNone(cc.find_command(path=Path(d) / "missing.xml"))

    def test_remote_file_gets_cc_5(self):
        import cubase_commands as cc
        x = cc.remote_xml(("Mixer", "Edit Channel Settings"))
        self.assertIn("<addr>5</addr>", x)
        self.assertIn("<category>Mixer</category><action>Edit Channel Settings</action>", x)
        self.assertNotIn("<addr>5</addr>", cc.remote_xml())

    def test_finds_save_on_cmd_s_and_puts_it_on_cc_6(self):
        import tempfile
        from pathlib import Path
        import cubase_commands as cc
        xml = self.XML.replace('<item><string name="Name" value="Edit"/>',
                               '<item><string name="Name" value="File"/><list name="Commands" type="list">'
                               '<item><string name="Name" value="Save"/><string name="Key" value="Cmd+S"/></item>'
                               '</list></item>\n <item><string name="Name" value="Edit"/>')
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "Key Commands.xml"
            p.write_text(xml, encoding="utf-8")
            found = cc.find_command(cc.SAVE_KEYS, cc.SAVE_NAME, path=p)
        self.assertEqual(found, ("File", "Save"))
        x = cc.remote_xml(("Mixer", "Edit Channel Settings"), found)
        self.assertIn("<addr>6</addr>", x)
        self.assertIn("<category>File</category><action>Save</action>", x)


if __name__ == "__main__":
    unittest.main()


class SendTests(unittest.TestCase):
    def test_edit_channel_settings_is_a_press_only(self):
        import sys, types
        from unittest import mock
        sent = []
        class Out:
            def get_ports(self): return ["IAC Driver DS Commands"]
            def open_port(self, i): pass
            def send_message(self, m): sent.append(m)
        fake = types.ModuleType("rtmidi"); fake.MidiOut = Out
        with mock.patch.dict(sys.modules, {"rtmidi": fake}):
            import cubase_commands as cc
            c = cc.Commands()
            c.run(cc.CHANNEL_SETTINGS, wait=0)
            self.assertEqual(sent, [[0xBF, 5, 127]])          # a release would toggle it back
            sent.clear()
            c.run(cc.FOLD_ALL, wait=0)
            self.assertEqual(sent, [[0xBF, 1, 127], [0xBF, 1, 0]])


class HideChannelsTests(unittest.TestCase):
    def test_hide_fx_is_dmitrys_hide_fx_channels_preset(self):
        import cubase_commands as cc
        import ple_binary as B
        # the same binary test_ple_binary checks against Dmitry's own "Hide FX Channels.xml"
        self.assertEqual(cc.binaries(hide_media=cc.FX_MEDIA)[cc.SHOW],
                         B.encode([B.track_op(343, 0)], [B.media_type_is(12)], 1))
        self.assertEqual(cc.binaries(hide_media=cc.GROUP_MEDIA)[cc.SHOW],
                         B.encode([B.track_op(343, 0)], [B.media_type_is(11)], 1))


class HideInactiveTests(unittest.TestCase):
    def test_is_dmitrys_hide_unhide_disabled_tracks_preset(self):
        import re
        from pathlib import Path
        import cubase_commands as cc
        f = Path(__file__).with_name("fixtures") / "ple" / "Hide_Unhide disabled tracks.xml"
        mine = bytes.fromhex(re.sub(r"\s", "", re.search(r'<bin name="Preset">(.*?)</bin>',
                                                          f.read_text(encoding="utf-8"), re.S).group(1)))
        self.assertEqual(cc.binaries(hide_inactive=True)[cc.SHOW], mine)
