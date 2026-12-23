"""Sort into Folders against a simulated Cubase track list (4m41: 68 loose tracks, so with
the folders folded the list still doesn't fit and stays scrolled down to the loose tracks)."""
import re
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
        self.hidden_folders = set()
        self.reveal = True             # showing a folder shows its hidden tracks (Cubase, 4m42)

    # what Cubase shows
    def _all_rows(self):
        out = []
        for f in sorted(self.folders):
            if f not in self.hidden_folders and all(self.folders.get(f[:i]) for i in range(1, len(f))):
                out.append({"name": f[-1], "folder": True, "level": len(f) - 1, "path": f,
                            "y": len(out)})
                if self.folders[f]:
                    out += [{"name": t["name"], "folder": False, "level": len(f), "t": t}
                            for t in self.tracks if t["path"] == f and not t["hidden"]]
        out += [{"name": t["name"], "folder": False, "level": 0, "t": t}
                for t in self.tracks if t["path"] is None and not t["hidden"]]
        for i, r in enumerate(out):
            r["y"] = i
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
        if onto.get("folder"):                       # onto a folder row: at the folder's end
            for t in self.selected:
                t["path"] = onto["path"]
            return
        anchor = onto["t"]                           # on the line above a track: before it
        for t in self.selected:
            self.tracks.remove(t)
            t["path"] = anchor["path"]
            self.tracks.insert(self.tracks.index(anchor), t)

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
            inactive = p.get("hide_inactive")
            for t in self.tracks:
                if inactive and (t.get("disabled") or re.match(r"^\d\d[a-z]?_", t["name"])):
                    t["hidden"] = True                  # disabled, or a group/FX channel
                elif t["name"] in hide:
                    t["hidden"] = True
                elif t["name"] in p.get("show_names", ()) or \
                        (self.reveal and set(t["path"] or ()) & set(p.get("show_names", ()))):
                    t["hidden"] = False
            if inactive:                                # a folder with nothing left to show goes too
                self.hidden_folders |= {f for f in self.folders if any(
                    t["path"] and t["path"][:len(f)] == f for t in self.tracks) and all(
                    t["hidden"] for t in self.tracks if t["path"] and t["path"][:len(f)] == f)}
            for f in list(self.hidden_folders):
                if f[-1] in p.get("show_names", ()):
                    self.hidden_folders.discard(f)
        elif name == cc.SELECT and p.get("select_shows") is not None:
            shows = set(p["select_shows"])              # the Select preset showing tracks
            for t in self.tracks:
                if t["name"] in shows or (self.reveal and set(t["path"] or ()) & shows):
                    t["hidden"] = False
            for f in list(self.hidden_folders):
                if f[-1] in shows:
                    self.hidden_folders.discard(f)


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


class SameNameTests(unittest.TestCase):
    """3m34: three PRIM Oboe tracks, only the second one used."""

    def setUp(self):
        self.ui = FakeCubase(FOLDERS, [], ["PRIM Oboe", "Pad 1", "PRIM Oboe", "PRIM Oboe"], screen=9)
        for i, t in enumerate(self.ui.tracks):
            t["n"] = i
        stay = {"dest": None, "why": "unticked"}
        self.moves = [dict(name="PRIM Oboe", **stay), {"name": "Pad 1", "dest": ("STRINGS",), "why": ""},
                      {"name": "PRIM Oboe", "dest": ("STRINGS",), "why": ""}, dict(name="PRIM Oboe", **stay)]

    def run_sort(self):
        with mock.patch.object(cc, "write_presets", self.ui.write_presets):
            return folder_sort.sort(self.ui, self.moves, cmd=self.ui)

    def test_the_used_one_moves(self):
        out = self.run_sort()
        self.assertEqual((sorted(out["moved"]), out["left"]), (["PRIM Oboe", "Pad 1"], []))
        self.assertEqual({t["n"] for t in self.ui.tracks if t["path"]}, {1, 2})

    def test_after_a_pause_right_after_the_drop_no_other_copy_moves(self):
        import front
        real, state = self.ui.drag, {"dropped": False, "paused": False}
        def drag(row, onto):
            real(row, onto)
            state["dropped"] = True
        def wait_change(before, limit=0):
            if state["dropped"] and not state["paused"]:
                state["paused"] = True
                raise front.Resumed()
        self.ui.drag, self.ui.wait_change = drag, wait_change
        out = self.run_sort()
        self.assertEqual(sorted(out["moved"]), ["PRIM Oboe", "Pad 1"])
        self.assertEqual({t["n"] for t in self.ui.tracks if t["path"]}, {1, 2})

    def test_one_deleted_since_the_save_none_is_touched(self):
        del self.ui.tracks[0]
        out = self.run_sort()
        self.assertEqual(out["moved"], ["Pad 1"])
        self.assertEqual([n for n, why in out["left"] if "Rescan" in why], ["PRIM Oboe"])
        self.assertEqual({t["n"] for t in self.ui.tracks if t["path"]}, {1})


PAD = (SD, "SYNTH PAD & LEAD")


class ChannelsAndOpenFoldersTests(unittest.TestCase):
    """With the project: tracks land above a folder's group/FX channels; at the end the folders
    with data (and those the tracks went to) are left open."""

    def setUp(self):
        inside = [(f"Zebra {i}", PAD) for i in range(10)] + \
                 [("12l_SYNTH PADS LOW DRY", PAD), ("12m_SYNTH PADS HIGH DRY", PAD),
                  ("12n_SYNTH LEADS DRY", PAD), ("Old Cello", ("STRINGS", "S+A PRIM")),
                  ("07a_STR MELODY DRY", ("STRINGS",))]
        loose = [f"Pad {i}" for i in range(5)] + ["BG 1"]
        self.ui = FakeCubase(FOLDERS, inside, loose, screen=8)
        self.ui.tracks[12]["hidden"] = True           # 12n is hidden in the template
        self.project = {"tracks": [{"name": t["name"], "path": t["path"], "hidden": t["hidden"]}
                                   for t in self.ui.tracks]}
        self.moves = [{"name": n, "dest": PAD if n.startswith("Pad") else ("BAND",), "why": ""}
                      for n in loose]

    def run_sort(self, open_after=()):
        with mock.patch.object(cc, "write_presets", self.ui.write_presets):
            return folder_sort.sort(self.ui, self.moves, cmd=self.ui, project=self.project,
                                    open_after=open_after)

    def test_tracks_go_above_the_group_and_fx_channels(self):
        out = self.run_sort()
        self.assertEqual(out["stopped"], "")
        self.assertEqual(sorted(out["moved"]), ["BG 1"] + [f"Pad {i}" for i in range(5)])
        in_pad = [t["name"] for t in self.ui.tracks if t["path"] == PAD]
        self.assertEqual(in_pad, [f"Zebra {i}" for i in range(10)] + [f"Pad {i}" for i in range(5)]
                         + ["12l_SYNTH PADS LOW DRY", "12m_SYNTH PADS HIGH DRY", "12n_SYNTH LEADS DRY"])

    def test_at_the_end_disabled_tracks_and_channels_are_hidden(self):
        for t in self.ui.tracks:                       # the template's Zebras are disabled
            if t["name"].startswith("Zebra"):
                t["disabled"] = True
        self.run_sort(open_after={("STRINGS", "S+A PRIM")})
        hidden = {t["name"] for t in self.ui.tracks if t["hidden"]}
        self.assertTrue({"12l_SYNTH PADS LOW DRY", "12m_SYNTH PADS HIGH DRY", "07a_STR MELODY DRY"} <= hidden)
        self.assertTrue({f"Zebra {i}" for i in range(10)} <= hidden)
        self.assertNotIn("Old Cello", hidden)          # enabled: stays
        self.assertFalse(hidden & ({"BG 1"} | {f"Pad {i}" for i in range(5)}))


class PauseTests(unittest.TestCase):
    """A pause (front.Resumed) redoes the batch; tracks a drag already let go of count."""

    def test_paused_right_after_a_drag(self):
        import front
        t = SortTests()
        t.setUp()
        ui = t.ui
        real = ui.drag
        state = {"dropped": False, "paused": False}
        def drag(row, onto):
            real(row, onto)
            state["dropped"] = True
        def wait_change(before, limit=0):           # the mouse moved just after the drop
            if state["dropped"] and not state["paused"]:
                state["paused"] = True
                raise front.Resumed()
        ui.drag, ui.wait_change = drag, wait_change
        out = t.run_sort()
        self.assertEqual(out["stopped"], "")
        self.assertEqual(sorted(out["moved"]), sorted(m["name"] for m in t.moves if m["dest"]))
        self.assertEqual([n for n, why in out["left"] if "no longer" in why], [])

    def test_paused_before_a_drag_redoes_it(self):
        import front
        t = SortTests()
        t.setUp()
        ui = t.ui
        real = ui.click
        state = {"n": 0}
        def click(row, add=False):
            state["n"] += 1
            if state["n"] == 1:
                raise front.Resumed()
            real(row, add)
        ui.click = click
        out = t.run_sort()
        self.assertEqual(sorted(out["moved"]), sorted(m["name"] for m in t.moves if m["dest"]))


class SlowCubaseTests(unittest.TestCase):
    def test_folder_row_late_is_waited_for(self):
        t = SortTests()
        t.setUp()
        ui = t.ui
        real = ui.rows
        state = {"late": 2}
        def rows(wait=0):                        # the first reads after the commands: no folders yet
            if state["late"] > 0:
                state["late"] -= 1
                return [r for r in real() if not r["folder"]]
            return real()
        ui.rows = rows
        out = t.run_sort()
        self.assertEqual(sorted(out["moved"]), sorted(m["name"] for m in t.moves if m["dest"]))

    def test_says_what_it_read_when_a_folder_is_missing(self):
        t = SortTests()
        t.setUp()
        t.ui.folders = {f: v for f, v in t.ui.folders.items() if f != ("BAND",)}   # BAND gone
        out = t.run_sort()
        why = dict(out["left"])["BG 1"]
        self.assertIn("BAND isn't on screen (folders read:", why)
        self.assertIn("SYNTHETICS & DESIGN", why)


class EndingTests(unittest.TestCase):
    """Whatever happens, a sort ends with the folders with data (and those open before, and
    those the tracks went to) open, and disabled tracks, groups and FX channels hidden."""

    def setUp(self):
        t = ChannelsAndOpenFoldersTests()
        t.setUp()
        for tr in t.ui.tracks:
            if tr["name"].startswith("Zebra"):
                tr["disabled"] = True
        t.project["folders"] = [{"path": f} for f in FOLDERS]
        self.t, self.ui = t, t.ui
        self.data = {("STRINGS", "S+A PRIM")}

    def assert_view(self):
        ui = self.ui
        for p in [("STRINGS",), ("STRINGS", "S+A PRIM"), (SD,), PAD, ("BAND",)]:
            self.assertTrue(ui.folders[p], p)
        hidden = {t["name"] for t in ui.tracks if t["hidden"]}
        self.assertTrue({f"Zebra {i}" for i in range(10)} <= hidden)
        self.assertIn("07a_STR MELODY DRY", hidden)
        self.assertNotIn("Old Cello", hidden)
        self.assertFalse(hidden & ({"BG 1"} | {f"Pad {i}" for i in range(5)}))

    def test_after_a_stop_too(self):
        real = self.ui.drag
        n = {"drags": 0}
        def drag(row, onto):
            n["drags"] += 1
            if n["drags"] == 2:
                raise folder_sort.Stop("Stopped.")
            real(row, onto)
        self.ui.drag = drag
        out = self.t.run_sort(open_after=self.data)
        self.assertEqual(out["stopped"], "Stopped.")
        hidden = {t["name"] for t in self.ui.tracks if t["hidden"]}
        self.assertTrue({f"Zebra {i}" for i in range(10)} <= hidden)
        self.assertTrue(self.ui.folders[("STRINGS", "S+A PRIM")])
        self.assertFalse(hidden & ({"BG 1"} | {f"Pad {i}" for i in range(5)}))

    def test_every_folder_stays_in_view_closed_unless_it_has_data(self):
        """Cubase's disabled filter hides a folder whose tracks are all disabled (4m42: WW)."""
        ui = self.ui
        ui.screen = 60
        ww = ("WW",)
        ui.folders[ww] = True                       # open before the sort
        ui.tracks.append({"name": "Flute 1", "path": ww, "hidden": False, "disabled": True})
        self.t.project["folders"].append({"path": ww})
        real = ui.run
        def run(name, wait=0):
            real(name, wait)
            if name == cc.SHOW and ui.presets.get("hide_inactive"):
                ui.hidden_folders.add(ww)
        ui.run = run
        self.t.run_sort(open_after=self.data)
        names = [r["name"] for r in ui.rows()]
        self.assertIn("WW", names)                   # in view
        self.assertFalse(ui.folders[ww])             # closed: no data
        self.assertNotIn("Flute 1", names)
        self.assert_view()

    def test_open_and_hide_presets_are_one_write(self):
        """Cubase reads a preset when its command arrives: Open and the last Show must not be
        rewritten in between."""
        seen = []
        real = self.ui.run
        def run(name, wait=0):
            seen.append((name, dict(self.ui.presets)))
            real(name, wait)
        self.ui.run = run
        self.t.run_sort(open_after=self.data)
        last_open = max(i for i, (n, _) in enumerate(seen) if n == cc.OPEN)
        hide = next(i for i in range(last_open, len(seen)) if seen[i][0] == cc.SHOW)
        self.assertIs(seen[hide][1].get("hide_inactive"), True)
        self.assertEqual(seen[last_open][1], seen[hide][1])
        self.assertEqual(seen[-1][0], cc.SELECT)        # then every folder shown again,
        self.assertEqual(seen[-1][1], seen[hide][1])    # from the same write
        self.assertIn("SYNTH FX", seen[-1][1].get("select_shows", ()))   # ends closed
        self.assertNotIn("BAND", seen[-1][1].get("select_shows", ()))   # open: not re-shown
        self.assert_view()

    def test_done_again_when_cubase_missed_the_open(self):
        real = self.ui.run
        missed = {"n": 0}
        def run(name, wait=0):
            if name == cc.OPEN and self.ui.presets.get("hide_inactive") and missed["n"] == 0:
                missed["n"] = 1                     # Cubase didn't act on it in time
                return
            real(name, wait)
        self.ui.run = run
        self.ui.screen = 40
        out = self.t.run_sort(open_after=self.data)
        self.assertEqual(out["stopped"], "")
        self.assert_view()


    def test_done_again_when_channels_stay(self):
        """1,846 tracks: Cubase ran a later step before hiding the channels. Re-sent, not
        rewritten."""
        real = self.ui.run
        missed = {"n": 0}
        writes = []
        realw = self.ui.write_presets
        def write(**names):
            writes.append(names)
            realw(**names)
        def run(name, wait=0):
            if name == cc.SHOW and self.ui.presets.get("hide_inactive") and missed["n"] == 0:
                missed["n"] = 1
                return
            real(name, wait)
        self.ui.run, self.ui.write_presets = run, write
        self.ui.screen = 40
        out = self.t.run_sort(open_after=self.data)
        self.assertEqual(out["stopped"], "")
        self.assertEqual(sum(1 for w in writes if w.get("hide_inactive")), 1)
        self.assert_view()

    def test_no_export_keeps_the_folders_open_on_screen(self):
        ui = self.ui
        ui.screen = 60
        ui.folders[("STRINGS",)] = ui.folders[("STRINGS", "S+A PRIM")] = True
        self.t.run_sort(open_after=None)
        self.assertTrue(ui.folders[("STRINGS", "S+A PRIM")])


class HiddenWhenSavedTests(unittest.TestCase):
    """4m42: saved with the hide-disabled preset on, so PERC's channels are hidden in the file;
    showing PERC/ORCHESTRAL by name brought them back, flooding the list and the end view."""

    def setUp(self):
        perc, orch, cine = ("PERC",), ("PERC", "ORCHESTRAL"), ("PERC", "ORCHESTRAL", "CINEPERC")
        hp, piano = ("HARP & PIANO",), ("HARP & PIANO", "PIANO")
        folders = [perc, orch, cine, hp, piano, ("WW",)]
        inside = [(f"03{chr(97 + i % 11)}_PERC CH {i} DRY", orch) for i in range(40)] + \
                 [(f"Cine {i}", cine) for i in range(15)] + [("Piano Plucky", cine), ("Piano Gongs", cine)] + \
                 [("Steinway", piano), ("06a_PIANO DRY", piano), ("06b_PIANO RVB", piano)] + \
                 [("Flute 1", ("WW",))]
        self.ui = FakeCubase(folders, inside, [], screen=14)
        for t in self.ui.tracks:                  # hidden when saved: channels, disabled tracks
            if t["name"][:2].isdigit() or t["name"].startswith("Cine") or t["name"] == "Flute 1":
                t["hidden"] = t["disabled"] = True
        self.ui.tracks[-1]["disabled"] = True
        self.project = {"tracks": [{"name": t["name"], "path": t["path"], "hidden": t["hidden"]}
                                   for t in self.ui.tracks], "folders": [{"path": f} for f in folders]}
        self.moves = [{"name": n, "dest": piano, "src": cine, "why": ""}
                      for n in ("Piano Plucky", "Piano Gongs")]
        self.ui.hidden_folders.add(("WW",))      # all disabled: the hide preset took it

    def run_sort(self):
        with mock.patch.object(cc, "write_presets", self.ui.write_presets):
            return folder_sort.sort(self.ui, self.moves, cmd=self.ui, project=self.project,
                                    open_after=None)

    def test_moves_and_ends_clean(self):
        out = self.run_sort()
        where = {t["name"]: t["path"] for t in self.ui.tracks}
        self.assertEqual(where["Piano Plucky"], ("HARP & PIANO", "PIANO"), out)
        self.assertEqual(where["Piano Gongs"], ("HARP & PIANO", "PIANO"), out)
        piano = [t["name"] for t in self.ui.tracks if t["path"] == ("HARP & PIANO", "PIANO")]
        self.assertLess(piano.index("Piano Gongs"), piano.index("06a_PIANO DRY"))
        self.assertEqual(out["stopped"], "")
        shown = [r["name"] for r in self.ui._all_rows()]
        self.assertFalse([n for n in shown if n[:2].isdigit()], shown)   # no channels
        self.assertIn("WW", shown)
        self.assertNotIn("Flute 1", shown)


class SharedFolderNameTests(unittest.TestCase):
    """1m09: WW, BRASS and STRINGS each have an ENSEMBLE folder, only WW's in use. Showing the
    closed ones by name brought back every disabled track in WW's, which was open."""

    def setUp(self):
        ens, albions = ("WW", "ENSEMBLE"), ("WW", "ENSEMBLE", "SF ALBIONS WW")
        bass = ("SYNTHETICS/DESIGN", "SYNTH BASS")
        folders = [("WW",), ens, albions, ("WW", "BWW"), ("BRASS",), ("BRASS", "ENSEMBLE"), ("STRINGS",),
                   ("STRINGS", "ENSEMBLE"), ("STRINGS", "S+A PRIM"), bass[:1], bass]
        off = [("Iceni Ww Low Longs", albions), ("Uist Ww Hi Longs T", albions), ("Flute 1", ("WW", "BWW")),
               ("A1 Brass", ("BRASS", "ENSEMBLE")), ("VII Str Ens Pizz", ("STRINGS", "ENSEMBLE"))]
        used = [("Tundra Ww High Longs", albions), ("PRIM Vln Sus", ("STRINGS", "S+A PRIM"))]
        self.ui = FakeCubase(folders, used + off + [("12k_SYNTH BASS DRY", bass)], ["Ziggy Anger Manager"], screen=40)
        for t in self.ui.tracks:
            t["disabled"] = (t["name"], t["path"]) in off
        self.project = {"folders": [{"path": f} for f in folders],
                        "tracks": [dict(t, at=i, data=not t["disabled"]) for i, t in enumerate(self.ui.tracks)]}
        self.moves = [{"name": "Ziggy Anger Manager", "dest": bass, "why": "", "at": 99}]

    def run_sort(self):
        with mock.patch.object(cc, "write_presets", self.ui.write_presets):
            return folder_sort.sort(self.ui, self.moves, cmd=self.ui, project=self.project,
                                    open_after=folder_sort.folder_plan.used_folders(self.project, self.moves))

    def test_ends_with_disabled_tracks_hidden_and_only_folders_in_use_open(self):
        out = self.run_sort()
        self.assertEqual((out["moved"], out["stopped"]), (["Ziggy Anger Manager"], ""))
        rows = self.ui._all_rows()
        self.assertEqual([r["name"] for r in rows if not r["folder"]],
                         ["PRIM Vln Sus", "Ziggy Anger Manager", "Tundra Ww High Longs"])
        names = [r["name"] for r in rows if r["folder"]]
        self.assertIn("BRASS", names)                    # all disabled: in view, closed
        self.assertIn("BWW", names)
        self.assertFalse(self.ui.folders[("BRASS",)])
        self.assertFalse(self.ui.folders[("WW", "BWW")])

    def test_says_so_when_disabled_tracks_stay_on_screen(self):
        real = self.ui.run
        def run(name, wait=0):
            if not (name == cc.SHOW and self.ui.presets.get("hide_inactive")):   # never acted on
                real(name, wait)
        self.ui.run = run
        self.assertIn("Disabled tracks still shown", self.run_sort()["stopped"])


class OpenOnScreenTests(unittest.TestCase):
    def test_reads_open_folders(self):
        rows = [{"name": "A", "folder": True, "level": 0}, {"name": "B", "folder": True, "level": 1},
                {"name": "x", "folder": False, "level": 2}, {"name": "C", "folder": True, "level": 1},
                {"name": "D", "folder": True, "level": 0}]
        self.assertEqual(folder_sort.open_on_screen(rows), {("A",), ("A", "B")})

    def test_parents_scrolled_off_are_left_out(self):
        rows = [{"name": "B", "folder": True, "level": 1}, {"name": "x", "folder": False, "level": 2}]
        self.assertEqual(folder_sort.open_on_screen(rows), set())


class RoutedElsewhereSortTests(unittest.TestCase):
    """A track already inside a folder, re-routed to a group of another folder, moves there."""

    def test_moves_out_of_its_folder_into_the_new_one(self):
        t = ChannelsAndOpenFoldersTests()
        t.setUp()
        ui = t.ui
        ui.screen = 20                          # folded, every folder fits (as in Cubase)
        ui.tracks.insert(0, {"name": "Shaker", "path": ("BAND",), "hidden": False})
        ui.tracks.insert(0, {"name": "Kit", "path": ("BAND",), "hidden": False})
        t.project = {"tracks": [{"name": x["name"], "path": x["path"], "hidden": x["hidden"]}
                                for x in ui.tracks], "folders": [{"path": f} for f in FOLDERS]}
        t.moves = [{"name": "Shaker", "dest": PAD, "src": ("BAND",), "why": ""}] + \
                  [dict(m, src=None) for m in t.moves]
        out = t.run_sort()
        self.assertEqual(out["stopped"], "")
        where = {x["name"]: x["path"] for x in ui.tracks}
        self.assertEqual(where["Shaker"], PAD, out)
        self.assertEqual(where["Kit"], ("BAND",))               # its neighbour stays
        self.assertIn("Shaker", out["moved"])
        pad = [x["name"] for x in ui.tracks if x["path"] == PAD]
        self.assertLess(pad.index("Shaker"), pad.index("12l_SYNTH PADS LOW DRY"))   # above the groups
        self.assertEqual([x["name"] for x in ui.tracks if x["hidden"] and not x["name"][:2].isdigit()
                          and not x.get("disabled")], [])

    def test_channels_of_the_folders_above_are_out_of_the_way(self):
        """4m42: opening CINEPERC opened ORCHESTRAL, whose ~45 channels pushed HARP & PIANO off
        screen ("isn't on screen"). The folders above src and dest have theirs hidden too."""
        t = ChannelsAndOpenFoldersTests()
        t.setUp()
        ui = t.ui
        ui.screen = 20
        chans = [{"name": f"12{chr(97 + i % 26)}{i}_SD CHANNEL", "path": (SD,), "hidden": False}
                 for i in range(30)]
        ui.tracks[:0] = chans + [{"name": "Piano Plucky", "path": (SD, "SYNTH BASS"), "hidden": False}]
        t.project = {"tracks": [{"name": x["name"], "path": x["path"], "hidden": x["hidden"]}
                                for x in ui.tracks], "folders": [{"path": f} for f in FOLDERS]}
        t.moves = [{"name": "Piano Plucky", "dest": ("STRINGS", "S+A PRIM"),
                    "src": (SD, "SYNTH BASS"), "why": ""}]
        out = t.run_sort()
        self.assertIn("Piano Plucky", out["moved"], out)
        where = {x["name"]: x["path"] for x in ui.tracks}
        self.assertEqual(where["Piano Plucky"], ("STRINGS", "S+A PRIM"))

    def test_never_dropped_below_the_channels(self):
        """D2 Snares went to the folder's end, below its channels, when the first channel
        wasn't on screen: now it's left where it is, with the reason."""
        t = ChannelsAndOpenFoldersTests()
        t.setUp()
        ui = t.ui
        ui.screen = 20
        t.project = {"tracks": [{"name": x["name"], "path": x["path"], "hidden": x["hidden"]}
                                for x in ui.tracks], "folders": [{"path": f} for f in FOLDERS]}
        t.moves = [{"name": "Pad 0", "dest": PAD, "src": None, "why": ""}]
        real = ui.rows
        ui.rows = lambda wait=0: [r for r in real(wait) if not r["name"].startswith("12l")]
        out = t.run_sort()
        self.assertNotIn("Pad 0", out["moved"])
        self.assertIsNone({x["name"]: x["path"] for x in ui.tracks}["Pad 0"])
        self.assertTrue(any("12l" in why for n, why in out["left"]), out)
