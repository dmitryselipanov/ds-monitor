"""Reading Cubase 15's Channel Settings window and routing list, from the text read in
Dmitry's pictures (fixtures/channel_settings, diagnose_channel_ocr.py, 2026-12-10)."""
import unittest
from pathlib import Path

from routing_apply import (Skip, is_settings_window, list_rows, output_field, parse_described,
                           pick_row, reads_as, search_text)

F = Path(__file__).with_name("fixtures") / "channel_settings"


def load(name):
    return parse_described((F / name).read_text(encoding="utf-8"))


class ReadingTests(unittest.TestCase):
    def test_window_title(self):
        self.assertTrue(is_settings_window("Channel Settings : Sketch Piano I [stereo]", "Sketch Piano I"))
        self.assertFalse(is_settings_window("Channel Settings : Sketch Piano II [stereo]", "Sketch Piano I"))
        self.assertFalse(is_settings_window("Cubase Pro Project by X - Untitled1", "Sketch Piano I"))

    def test_output_field(self):
        found, w, h = load("channel_window.txt")
        self.assertEqual(output_field(found, 2.0, "Stereo Out")[0], "Stereo Out")
        self.assertEqual(output_field(found, 2.0)[0], "Stereo Out")          # after the arrow
        self.assertEqual(output_field(found, 2.0, "12m_SYNTH PADS HIGH SUM")[0], "Stereo Out")

    def test_reads_as(self):
        self.assertTrue(reads_as("Sketch Piano |", "Sketch Piano I"))
        self.assertTrue(reads_as("12m_SYNTH PADS HIGH…", "12m_SYNTH PADS HIGH DRY"))   # cut short
        self.assertFalse(reads_as("12m_SYNTH PADS HIGH SUM", "12m_SYNTH PADS HIGH DRY"))
        self.assertFalse(reads_as("Stereo Out", "12m_SYNTH PADS HIGH DRY"))

    def test_search_box(self):
        found, w, h = load("routing_list_12m.txt")
        self.assertEqual(search_text(found, 2.0), "12m")
        found, w, h = load("routing_list_12m_cursor.txt")
        self.assertEqual(search_text(found, 2.0), "")                        # looked again then

    def test_filtered_list_picks_the_group(self):
        found, w, h = load("routing_list_12m.txt")
        rows = list_rows(found, 2.0)
        self.assertEqual([(r["heading"], r["text"]) for r in rows][:2],
                         [("Group", "12m_SYNTH PADS HIGH DRY"), ("Effect", "12m_SYNTH PADS HIGH PLATE")])
        self.assertEqual(pick_row(rows, "12m_SYNTH PADS HIGH DRY")["heading"], "Group")
        with self.assertRaises(Skip):
            pick_row(rows, "12k_SYNTH BASS DRY")

    def test_misread_zero_still_matches(self):
        rows = [{"text": "O6a_PIANO DRY", "heading": "Effect", "box": (0, 0, 0, 0)}]
        self.assertEqual(pick_row(rows, "06a_PIANO DRY")["text"], "O6a_PIANO DRY")
        with self.assertRaises(Skip) as e:
            pick_row([{"text": "06_PIANO ALL", "heading": "Group", "box": (0, 0, 0, 0)}], "06a_PIANO DRY")
        self.assertIn('read: "06_PIANO ALL"', str(e.exception))

    def test_whole_list(self):
        found, w, h = load("routing_list_open.txt")
        rows = list_rows(found, 2.0)
        self.assertEqual(pick_row(rows, "01b_WW HIGH LONGS DRY")["heading"], "Group")
        self.assertEqual(pick_row(rows, "Stereo Out")["heading"], "No Bus")
        self.assertNotIn("Group", [r["text"] for r in rows])


if __name__ == "__main__":
    unittest.main()


class FakeCubase:
    """Plays back the recorded windows: Channel Settings opens on the shortcut, the routing
    list on a click in the output field, typing filters it, a click on a row sets the output."""

    def __init__(self, output="Stereo Out"):
        self.output, self.open, self.listing, self.typed, self.clicks = output, False, False, "", []
        self.win = {"kCGWindowNumber": 193, "kCGWindowName": "Channel Settings : Sketch Piano I [stereo]",
                    "kCGWindowLayer": 0, "kCGWindowBounds": {"X": 947, "Y": 532, "Width": 1252, "Height": 553}}
        self.lst = {"kCGWindowNumber": 196, "kCGWindowName": "", "kCGWindowLayer": 3,
                    "kCGWindowBounds": {"X": 1551, "Y": 592, "Width": 344, "Height": 900}}

    def windows(self):
        return [w for w, on in ((self.win, self.open), (self.lst, self.listing)) if on]

    def wait_window(self, test, seconds=0):
        return next((w for w in self.windows() if test(w)), None)

    def shortcut(self, *k):
        self.open = True

    def read(self, w, area=None):
        if w is self.win:
            found, _, _ = load("channel_window.txt")
            found = [(self.output if t == "Stereo Out" else t, c, b) for t, c, b in found]
            return found, 2.0
        found, _, _ = load("routing_list_12m.txt" if self.typed else "routing_list_open.txt")
        found = [(self.typed if t == "12m" else t, c, b) for t, c, b in found]
        if self.typed:                           # Cubase keeps the entries containing the text
            found = [f for f in found if f[0] == self.typed or f[0] in ("X", "Group", "Effect")
                     or self.typed.lower() in f[0].lower()]
        return found, 2.0

    def click_at(self, w, x, y):
        self.clicks.append((w["kCGWindowNumber"], round(x), round(y)))
        if w is self.win and self.listing:        # a click outside the list just closes it
            self.listing = False
        elif w is self.win and (x, y) == (14, 14):
            self.open = False

    def click_box(self, w, box, s):
        if w is self.win:
            self.listing = True
        else:
            found, _, _ = load("routing_list_12m.txt")
            row = [t for t, c, b in found if b[1] == box[1]][0]
            self.output, self.listing = row, False

    def type(self, text):
        self.typed = text

    def press_return(self):
        self.returned = True
        if self.listing and self.typed:          # picks the highlighted first entry
            self.output, self.listing = self.typed, False


class FakeCommands:
    def run(self, name, wait=0):
        self.ran = name


class RemoteCommands(FakeCommands):
    """Generic Remote set up: CC 5 (Edit Channel Settings) opens the window, and closes it
    when it's open (toggle) unless `toggles` is False."""

    def __init__(self, ui, toggles=True):
        self.ui, self.toggles = ui, toggles

    def run(self, name, wait=0):
        import cubase_commands
        if name == cubase_commands.CHANNEL_SETTINGS:
            self.ui.open = not self.ui.open if self.toggles else True


class FixOneTests(unittest.TestCase):
    def run_fix(self, ui, target="12m_SYNTH PADS HIGH DRY", now="Stereo Out", cmd=None):
        from unittest import mock
        import cubase_commands
        from routing_apply import fix_one
        with mock.patch.object(cubase_commands, "write_presets"):
            return fix_one(ui, cmd or FakeCommands(), "Sketch Piano I", target, now)

    def test_opens_channel_settings_by_command_not_keystroke(self):
        ui = FakeCubase()
        ui.shortcut = lambda *k: self.fail("no keystroke when the command works")
        ui.click_at = lambda w, x, y: (w is ui.lst) or self.fail("closed by the command, not a click")
        self.assertEqual(self.run_fix(ui, cmd=RemoteCommands(ui)), "changed")
        self.assertFalse(ui.open)

    def test_close_button_when_the_command_doesnt_close_it(self):
        ui = FakeCubase()
        self.assertEqual(self.run_fix(ui, cmd=RemoteCommands(ui, toggles=False)), "changed")
        self.assertFalse(ui.open)
        self.assertIn((193, 14, 14), ui.clicks)

    def test_says_so_when_it_stays_open(self):
        from unittest import mock
        import cubase_commands
        from routing_apply import fix_one
        ui, notes = FakeCubase(), []
        real = ui.click_at
        ui.click_at = lambda w, x, y: None if w is ui.win and (x, y) == (14, 14) else real(w, x, y)
        with mock.patch.object(cubase_commands, "write_presets"):
            fix_one(ui, RemoteCommands(ui, toggles=False), "Sketch Piano I", "12m_SYNTH PADS HIGH DRY",
                    "Stereo Out", notes.append)
        self.assertTrue(ui.open)
        self.assertTrue(any("left open" in n for n in notes))

    def test_changes_the_output_and_closes_the_window(self):
        ui = FakeCubase()
        self.assertEqual(self.run_fix(ui), "changed")
        self.assertEqual(ui.output, "12m_SYNTH PADS HIGH DRY")
        self.assertFalse(ui.open)
        self.assertIn((196, 120, 26), ui.clicks)          # clicked the search box before typing
        self.assertTrue(getattr(ui, "returned", False))   # only the target left: Return picks it

    def test_another_track_of_that_name_is_left_alone(self):
        ui = FakeCubase(output="06a_PIANO DRY")
        with self.assertRaises(Skip):
            self.run_fix(ui)
        self.assertEqual(ui.output, "06a_PIANO DRY")
        self.assertFalse(ui.open)

    def test_one_entry_left_misread_still_picked_with_return(self):
        ui = FakeCubase()
        real = ui.read
        def read(w, area=None):
            found, sc = real(w, area)
            if w is ui.lst:
                found = [("12m_SYNTH PADS HlGH DRY" if t == "12m_SYNTH PADS HIGH DRY" else t, c, b)
                         for t, c, b in found]
            return found, sc
        ui.read = read
        self.assertEqual(self.run_fix(ui), "changed")
        self.assertTrue(ui.returned)

    def test_list_closed_before_the_window_when_it_gives_up(self):
        ui = FakeCubase()
        real = ui.read
        def read(w, area=None):                   # the list never narrows to the target
            if w is ui.lst:
                return load("routing_list_open.txt")[0], 2.0
            return real(w, area)
        ui.read = read
        ui.search_ok = True
        with self.assertRaises(Exception):
            self.run_fix(ui, target="99z_NOWHERE DRY")
        self.assertFalse(ui.open)

    def test_uses_its_settings_window_left_open(self):
        ui = FakeCubase()
        ui.open = True
        ui.shortcut = lambda *k: self.fail("shouldn't open it again")
        self.assertEqual(self.run_fix(ui), "changed")
        self.assertFalse(ui.open)

    def test_field_read_misread_after_the_change(self):
        ui = FakeCubase()
        real = ui.read
        def read(w, area=None):
            if w is ui.lst and ui.typed:       # Cubase's search leaves the one group
                return [(ui.typed, 1.0, (73, 42, 0, 16)), ("Effect", 1.0, (102, 207, 0, 16)),
                        ("O6a_PIANO DRY", 1.0, (141, 241, 0, 16))], 2.0
            found, sc = real(w, area)
            if w is ui.win and ui.output != "Stereo Out":
                found = [("O6a_PIANO DRY" if t == ui.output else t, c, b) for t, c, b in found]
                found = [f for f in found if f[0] != "→"]          # arrow not read this time
            return found, sc
        ui.read = read
        self.assertEqual(self.run_fix(ui, target="06a_PIANO DRY"), "changed")

    def test_already_there(self):
        ui = FakeCubase(output="12m_SYNTH PADS HIGH DRY")
        self.assertEqual(self.run_fix(ui, now=None), "already there")


class RunTests(unittest.TestCase):
    """fix() over several tracks: one track's trouble doesn't end the run."""

    def run_all(self, ui, fixes, cmd=None):
        from unittest import mock
        import cubase_commands
        import routing_apply
        ui.close = lambda: None
        cmd = cmd or RemoteCommands(ui)
        cmd.close = lambda: None
        with mock.patch.object(cubase_commands, "write_presets"), \
                mock.patch.object(cubase_commands, "installed", return_value=True), \
                mock.patch.object(cubase_commands, "Commands", return_value=cmd), \
                mock.patch.object(routing_apply, "Cubase", return_value=ui):
            return routing_apply.fix(fixes)

    def test_goes_on_after_a_track_that_wont_open_and_counts_one_already_fixed(self):
        ui = FakeCubase()
        cmd = RemoteCommands(ui)
        real = cmd.run
        def run(name, wait=0):                     # the first track's window never opens
            import cubase_commands
            if name == cubase_commands.CHANNEL_SETTINGS and getattr(cmd, "track", "") == "Ghost":
                return
            real(name, wait)
        cmd.run = run
        ui.shortcut = lambda *k: None
        import cubase_commands
        orig = cubase_commands.write_presets
        def presets(**kw):
            cmd.track = (kw.get("select_names") or [""])[0]
        from unittest import mock
        with mock.patch.object(cubase_commands, "write_presets", presets):
            out = self.run_all(ui, [{"track": "Ghost", "target": "12m_SYNTH PADS HIGH DRY", "now": "Stereo Out"},
                                    {"track": "Sketch Piano I", "target": "12m_SYNTH PADS HIGH DRY", "now": "Stereo Out"}],
                               cmd)
        self.assertEqual(out["stopped"], "")
        self.assertEqual(out["changed"], ["Sketch Piano I"])
        self.assertEqual([t for t, _ in out["left"]], ["Ghost"])

    def test_already_on_target_counts_as_done(self):
        ui = FakeCubase(output="12m_SYNTH PADS HIGH DRY")
        out = self.run_all(ui, [{"track": "Sketch Piano I", "target": "12m_SYNTH PADS HIGH DRY", "now": "Stereo Out"}])
        self.assertEqual((out["already"], out["left"]), (["Sketch Piano I"], []))
        self.assertFalse(ui.open)

    def test_a_change_not_read_back_is_tried_again_and_then_found_done(self):
        ui = FakeCubase()
        real = ui.read
        state = {"n": 0}
        def read(w, area=None):                    # first check after the change misreads
            found, sc = real(w, area)
            if w is ui.win and ui.output != "Stereo Out" and state["n"] < 8:
                state["n"] += 1
                found = [("???" if t == ui.output else t, c, b) for t, c, b in found]
            return found, sc
        ui.read = read
        out = self.run_all(ui, [{"track": "Sketch Piano I", "target": "12m_SYNTH PADS HIGH DRY", "now": "Stereo Out"}])
        self.assertEqual((out["changed"], out["already"], out["left"]), ([], ["Sketch Piano I"], []))


class PauseRunTests(RunTests):
    def test_a_pause_redoes_the_track_without_using_its_second_try(self):
        import front
        ui = FakeCubase()
        real = ui.type
        state = {"n": 0}
        def type_(text):
            state["n"] += 1
            if state["n"] <= 2:                          # paused twice while typing
                raise front.Resumed()
            real(text)
        ui.type = type_
        notes = []
        from unittest import mock
        import cubase_commands, routing_apply
        cmd = RemoteCommands(ui)
        cmd.close = lambda: None
        ui.close = lambda: None
        with mock.patch.object(cubase_commands, "write_presets"), \
                mock.patch.object(cubase_commands, "installed", return_value=True), \
                mock.patch.object(cubase_commands, "Commands", return_value=cmd), \
                mock.patch.object(routing_apply, "Cubase", return_value=ui):
            out = routing_apply.fix([{"track": "Sketch Piano I", "target": "12m_SYNTH PADS HIGH DRY",
                                      "now": "Stereo Out"}], note=notes.append)
        self.assertEqual((out["changed"], out["left"]), (["Sketch Piano I"], []))
        self.assertFalse(any("trying once more" in n for n in notes))
        self.assertFalse(ui.open)


class SlowWindowTests(FixOneTests):
    def test_window_not_drawn_yet_on_the_first_reads(self):
        ui = FakeCubase()
        real = ui.read
        state = {"n": 0}
        def read(w, area=None):
            if w is ui.win and state["n"] < 3:        # blank for the first three looks
                state["n"] += 1
                return [], 2.0
            return real(w, area)
        ui.read = read
        self.assertEqual(self.run_fix(ui, cmd=RemoteCommands(ui)), "changed")
