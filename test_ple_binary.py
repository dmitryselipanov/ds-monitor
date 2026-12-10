import re
import unittest
from pathlib import Path

import ple_binary as B

MINE = Path.home() / "Documents/Steinberg/Cubase/User Presets/Project Logical Editor"


def binary(path):
    s = path.read_text(encoding="utf-8")
    return bytes.fromhex(re.sub(r"\s", "", re.search(r'<bin name="Preset">(.*?)</bin>', s, re.S).group(1)))


class EncoderTests(unittest.TestCase):
    def test_strings_and_class_references(self):
        b = B.encode([], [B.token(101), B.name_is("Rhodes"), B.token(104), B.name_is("Gtr"),
                          B.token(102)], 6)
        self.assertEqual(b.count(b"leToken"), 1)
        self.assertIn(b"Rhodes\x00\xef\xbb\xbf", b)
        self.assertTrue(b.endswith(B.TAIL))


@unittest.skipUnless((MINE / "Hide FX Channels.xml").exists(), "needs Dmitry's presets")
class RebuildTests(unittest.TestCase):
    """The encoder against presets Cubase 15 wrote."""

    def test_hide_fx_channels(self):
        self.assertEqual(B.encode([B.track_op(343, 0)], [B.media_type_is(12)], 1),
                         binary(MINE / "Hide FX Channels.xml"))

    def test_select_all_groups_fx(self):
        mt = lambda v: B.condition("leMediaTypeTarget", 200, B.Obj("LeMediaTypeValue", ("u32", v)),
                                   (0, 255, 0))
        self.assertEqual(B.encode([], [B.token(101), mt(11), B.token(104), mt(12), B.token(102)], 6),
                         binary(MINE / "Select All Groups:FX.xml"))


FIXTURES = Path(__file__).with_name("fixtures") / "ple"


class DmitrysPresetsTests(unittest.TestCase):
    """Presets Dmitry sent (fixtures/ple, Cubase 15, 2026-12-10), rebuilt byte for byte."""

    def test_hide_disabled_groups_and_fx(self):
        mt = lambda v: B.condition("leMediaTypeTarget", 200, B.Obj("LeMediaTypeValue", ("u32", v)),
                                   (0, 255, 0))
        built = B.encode([B.track_op(343, 0)],
                         [B.token(101), B.flags_are(8), B.token(104), mt(11), B.token(104), mt(12),
                          B.token(102), B.token(103), B.container_type_is(1)], 1)
        self.assertEqual(built, binary(FIXTURES / "Hide_Unhide disabled tracks.xml"))

    def test_hide_fx_and_group_channels(self):
        for name, media in (("Hide FX Channels.xml", 12), ("Hide Group Channels.xml", 11)):
            self.assertEqual(B.encode([B.track_op(343, 0)], [B.media_type_is(media)], 1),
                             binary(FIXTURES / name), name)


if __name__ == "__main__":
    unittest.main()
