"""Sort into Folders against a simulated Cubase track list (4m41: 68 loose tracks, so with
the folders folded the list still doesn't fit and stays scrolled down to the loose tracks)."""
import unittest
from unittest import mock

import cubase_commands as cc
import folder_sort


class FakeCubase:
    """Folders (path → open?), tracks {name, path, hidden}; the window shows the last
    `screen` rows of the list (Cubase keeps it scrolled down to where the loose tracks are)."""

    def __init__(self, folders, inside, loose, screen=8):
        self.folders = {f: True for f in folders}
        self.tracks = [{"name": n, "path": p, "hidden": False} for n, p in inside] + \
                      [{"name": n, "path": None, "hidden": False} for n in loose]
        self.screen, self.selected, self.presets = screen, [], {}

    # what Cubase shows
    def _all_rows(self):
        out = []
        for f in sorted(self.folders):
            if all(self.folders.get(f[:i]) for i in range(1, len(f))):
                out.append({"name": f[-1], "folder": True, "level": len(f) - 1, "path": f})
                if self.folders[f]:
                    out += [{"name": t["name"], "folder": False, "level": len(f), "t": t}
                            for t in self.tracks if t["path"] == f and not t["hidden"]]
        out += [{"name": t["name"], "folder": False, "level": 0, "t": t}
                for t in self.tracks if t["path"] is None and not t["hidden"]]
        return out

    def rows(self, wait=0):
        return self._all_rows()[-self.screen:]

    def signature(self):
        return repr([r["name"] for r in self.rows()])

    def wait_change(self, before, limit=0):
        pass

    def click(self, row, add=False):
        self.selected = (self.selected if add else []) + [row["t"]]

    def drag(self, row, onto):
        for t in self.selected:
            t["path"] = onto["path"]

    # the DS Sort commands
    def write_presets(self, **names):
        self.presets = names

    def run(self, name, wait=0):
        p = self.presets
        if name == cc.FOLD_ALL:
            self.folders = {f: False for f in self.folders}
        elif name == cc.OPEN:
            for f in self.folders:
                if f[-1] in p.get("open_names", ()):
                    self.folders[f] = True
        elif name == cc.SHOW:
            hide = set(p.get("hide_names", ()))
            for t in self.tracks:
                if t["name"] in hide:
                    t["hidden"] = True
                elif t["name"] in p.get("show_names", ()):
                    t["hidden"] = False


SD = "SYNTHETICS & DESIGN"
FOLDERS = [("BAND",), (SD,), (SD, "SYNTH BASS"), (SD, "SYNTH FX"), (SD, "SYNTH PAD & LEAD"),
           ("STRINGS",), ("STRINGS", "S+A PRIM"), (SD, "SYNTH IMPACT & TRANS")]


class SortTests(unittest.TestCase):
    def setUp(self):
        loose = [f"Pad {i}" for i in range(12)] + ["Menace Bass", "Wide Bassss", "BG 1", "Cello (D)",
                                                  "High Atmo 2", "Kept", "PRIM Vln Sus (D)",
                                                  "PRIM Vln Sus", "Sub Boom Menu", "Sub Boom Menu"]
        inside = [("Serum Bass", (SD, "SYNTH BASS"))] + [(f"Zebra {i}", (SD, "SYNTH PAD & LEAD")) for i in range(10)]
        self.ui = FakeCubase(FOLDERS, inside, loose, screen=8)
        dest = {"Menace Bass": (SD, "SYNTH BASS"), "Wide Bassss": (SD, "SYNTH BASS"),
                "BG 1": ("BAND",), "Cello (D)": ("STRINGS",), "High Atmo 2": (SD, "SYNTH FX"),
                "PRIM Vln Sus (D)": ("STRINGS",), "PRIM Vln Sus": ("STRINGS", "S+A PRIM"),
                "Sub Boom Menu": (SD, "SYNTH IMPACT & TRANS")}
        self.moves = [{"name": n, "dest": dest.get(n, (SD, "SYNTH PAD & LEAD") if n.startswith("Pad") else None),
                       "why": "Stereo Out" if n == "Kept" else ""} for n in loose]
        self.moves[-1] = dict(self.moves[-1], dest=None, why="unticked")   # one Sub Boom Menu stays

    def run_sort(self):
        with mock.patch.object(cc, "write_presets", self.ui.write_presets):
            return folder_sort.sort(self.ui, self.moves, cmd=self.ui)

    def test_moves_every_track_even_when_the_folders_are_scrolled_out_of_view(self):
        out = self.run_sort()
        self.assertEqual(out["stopped"], "")
        self.assertEqual(sorted(out["moved"]), sorted(m["name"] for m in self.moves if m["dest"]))
        self.assertEqual([t["path"] for t in self.ui.tracks if t["name"] == "Sub Boom Menu"],
                         [(SD, "SYNTH IMPACT & TRANS"), None])      # the unticked one stays
        self.assertEqual({t["name"]: t["path"] for t in self.ui.tracks}["PRIM Vln Sus"], ("STRINGS", "S+A PRIM"))
        where = {t["name"]: t["path"] for t in self.ui.tracks}
        self.assertEqual(where["Menace Bass"], (SD, "SYNTH BASS"))
        self.assertEqual(where["Pad 11"], (SD, "SYNTH PAD & LEAD"))
        self.assertEqual(where["Cello (D)"], ("STRINGS",))
        self.assertIsNone(where["Kept"])
        self.assertEqual(out["left"], [("Kept", "Stereo Out")])

    def test_everything_hidden_is_shown_again(self):
        self.run_sort()
        self.assertEqual([t["name"] for t in self.ui.tracks if t["hidden"]], [])

    def test_shown_again_when_it_stops(self):
        def stop(row, onto):
            raise folder_sort.Stop("Stopped because the mouse was moved.")
        self.ui.drag = stop
        out = self.run_sort()
        self.assertIn("mouse", out["stopped"])
        self.assertEqual([t["name"] for t in self.ui.tracks if t["hidden"]], [])


if __name__ == "__main__":
    unittest.main()
