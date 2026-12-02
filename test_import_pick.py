"""Picking the right row when several rows in Cubase's Import Options share a name
(2m24 Drug Dealer: eleven "Modular" rows, one of them audio; two "Drum Mach")."""
import unittest
from pathlib import Path

from import_select import Frame, Skip, folder_of, pick, select
from test_import_select import FakeDialog
from tracks_with_data import select_hint, summarize

FIXTURE = Path(__file__).with_name("fixtures") / "import_icons_cubase15.png"


def rows(spec):
    """(text, indent, kind) → rows as Frame.rows() gives them, plus an icon reader."""
    out = [{"text": t, "x": 10 * d, "y": i, "kind": k} for i, (t, d, k) in enumerate(spec)]
    return out, (lambda r: r["kind"])


MODULAR = [("SYNTHETICS/DESIGN", 0, None),
           ("SYNTH DRUMS -- PERC", 1, None), ("Modular", 2, "midi"),
           ("SYNTH BASS", 1, None), ("Modular", 2, "midi"), ("Modular", 2, "audio"),
           ("SYNTH PAD -- LEAD", 1, None), ("Modular", 2, "midi")]


class PickTests(unittest.TestCase):
    def test_audio_icon_settles_it(self):
        r, icon = rows(MODULAR)
        hits = [i for i, x in enumerate(r) if x["text"] == "Modular"]
        self.assertEqual(pick(r, hits, {"kind": "audio", "folder": "SYNTH BASS", "nth": 0, "of": 1}, icon, 1), 5)

    def test_folder_settles_it(self):
        r, icon = rows(MODULAR)
        hits = [i for i, x in enumerate(r) if x["text"] == "Modular"]
        self.assertEqual(pick(r, hits, {"kind": "midi", "folder": "SYNTH PAD", "nth": 0, "of": 1}, icon, 1), 7)
        self.assertEqual(folder_of(r, 5, 1), "SYNTH BASS")

    def test_order_when_every_row_was_exported(self):
        r, icon = rows([("SYNTH DRUMS -- PERC", 0, None), ("Drum Mach", 1, "midi"), ("Drum Mach", 1, "midi")])
        self.assertEqual(pick(r, [1, 2], {"kind": "midi", "folder": "SYNTH DRUMS", "nth": 1, "of": 2}, icon, 1), 2)

    def test_twins_are_left_alone(self):
        r, icon = rows([("SYNTH DRUMS -- PERC", 0, None), ("Drum Mach", 1, "midi"), ("Drum Mach", 1, "midi")])
        with self.assertRaises(Skip) as e:
            pick(r, [1, 2], {"kind": "midi", "folder": "SYNTH DRUMS", "nth": 0, "of": 1}, icon, 1)
        self.assertIn("2 MIDI rows have that name in SYNTH DRUMS", str(e.exception))

    def test_unreadable_icon_doesnt_guess(self):
        r, _ = rows(MODULAR)
        hits = [i for i, x in enumerate(r) if x["text"] == "Modular"]
        with self.assertRaises(Skip):
            pick(r, hits, {"kind": "audio", "folder": None, "nth": 0, "of": 1}, lambda row: None, 1)


class HintTests(unittest.TestCase):
    def test_hint_from_the_export(self):
        tracks = [{"name": "Drum Mach", "g": "12f_SYNTH PERC MID DRY", "parts": [{"m": 0, "n": [[0, 1, 1, 0]]}]},
                  {"name": "Modular", "g": "12k_SYNTH BASS DRY", "parts": [{"m": 0, "a": 1, "n": []}]},
                  {"name": "Modular", "parts": []},                     # enabled, empty
                  {"name": "Modular Dark Verb", "g": "12l_SYNTH PADS LOW DRY", "parts": [{"m": 0, "a": 1, "n": []}]}]
        by = {r["name"]: select_hint(r) for r in summarize(tracks)}
        self.assertEqual(by["Drum Mach"], {"kind": "midi", "folder": "SYNTH DRUMS", "nth": 0, "of": 1})
        self.assertEqual(by["Modular"], {"kind": "audio", "folder": "SYNTH BASS", "nth": 0, "of": 2})
        self.assertEqual(by["Modular Dark Verb"]["folder"], "SYNTH PAD")


class IconTests(unittest.TestCase):
    """The icon column of a real Import Options screenshot (Cubase 15; 1.62 px per point)."""

    def setUp(self):
        from PIL import Image
        im = Image.open(FIXTURE).convert("RGB")
        w, h = im.size
        px = lambda x, y: im.getpixel((x, y)) if 0 <= x < w and 0 <= y < h else (30, 30, 30)
        self.frame = Frame([], w, h, px, 1.62, headers=((0, 0), (0, 0)))

    def test_midi_and_audio_icons(self):
        x = 70.5                                  # where the names start
        for y, kind in [(32, "midi"), (64, "midi"), (128, "midi"), (193, "audio"),
                        (258, "audio"), (290, "midi"), (322, "midi")]:
            self.assertEqual(self.frame.icon({"x": x, "y": y}), kind, y)

    def test_folder_row_has_no_track_icon(self):
        self.assertIsNone(self.frame.icon({"x": 70.5, "y": 96}))


class Dialog(FakeDialog):
    """FakeDialog with indents and icons."""

    def __init__(self, spec, **kw):
        super().__init__([t for t, _, _ in spec], **kw)
        self.spec = spec

    def _results(self):
        # Cubase shows the folders above a matching track too
        hit = [i for i, n in enumerate(self.names) if self.query.lower() in n.lower() or i in self.ticked]
        keep = set(hit)
        for i in hit:
            d = self.spec[i][1]
            for j in range(i - 1, -1, -1):
                if self.spec[j][1] < d:
                    keep.add(j)
                    d = self.spec[j][1]
        return sorted(keep)

    def rows(self):
        return [{"text": self.names[i], "y": i, "x": 10 * self.spec[i][1]}
                for i in self._results()[self.top:self.top + self.page]]

    def icon(self, row):
        return self.spec[row["y"]][2]


class SelectTests(unittest.TestCase):
    def test_ticks_the_audio_modular_and_leaves_twin_drum_machs(self):
        spec = [("SYNTH DRUMS -- PERC", 1, None), ("Drum Mach", 2, "midi"), ("Drum Mach", 2, "midi")] + MODULAR[3:]
        d = Dialog(spec, page=20)
        out = select(d, ["Drum Mach", "Modular"], hints={
            "Drum Mach": {"kind": "midi", "folder": "SYNTH DRUMS", "nth": 0, "of": 1},
            "Modular": {"kind": "audio", "folder": "SYNTH BASS", "nth": 0, "of": 1}})
        self.assertEqual(out["done"], ["Modular"])
        self.assertEqual(d.ticked, {5})                       # the audio Modular in SYNTH BASS
        self.assertEqual([n for n, _ in out["skipped"]], ["Drum Mach"])


if __name__ == "__main__":
    unittest.main()
