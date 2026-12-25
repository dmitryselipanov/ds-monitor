"""The routing check of one saved cue and the quiet check after each save (routing_check.py)."""

import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import cpr_routing as cr
import folder_plan
import routing_check as rc
from test_cpr_routing import bus, channel
from test_cue_saved import monitor


def row(name, tail=b""):
    """A track-list row holding two parts, then its attributes."""
    n = name.encode() + b"\0\xef\xbb\xbf"
    u = lambda v: v.to_bytes(4, "big")
    body = u(len(n)) + n + u(0) + u(1) + u(2) + u(2) + b"\x80\0\x41\x01" * 2
    return b"\x80\0\0\xbf" + u(len(body)) + body + tail


HIDDEN = folder_plan.HIDDEN + b"\0\1" + b"\0" * 7 + b"\1"
SHOWN = folder_plan.HIDDEN + b"\0\1" + b"\0" * 8
DISABLED = folder_plan.DISABLED + b"\0" * 7 + b"\1"
GROUPS = bus(10, 14, "01d_WW SHORTS DRY") + bus(11, 14, "12l_SYNTH PADS LOW DRY") + bus(300, 18, "Stereo Out")
TEMPLATE = GROUPS + row("Clarinet I Shorts") + channel("Clarinet I Shorts", 10)
CUE = (GROUPS + row("Clarinet I Shorts", SHOWN) + channel("Clarinet I Shorts", 300)     # lost its group
       + row("Mid Pad") + channel("Mid Pad", 11)                                        # fine
       + row("Old Idea", b"." * 900 + HIDDEN) + channel("Old Idea", 300)                # hidden
       + row("Cello Perf (D)") + channel("Cello Perf (D)", 300)                         # a double
       + row("Unused", DISABLED) + channel("Unused", 300))


class Files(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.template = self.root / "template.cpr"
        self.template.write_bytes(TEMPLATE)
        self.cue = self.make("2m17 Chase")
        p = mock.patch.object(cr, "TEMPLATE_CACHE", self.root / "cache.json")
        p.start()
        self.addCleanup(p.stop)
        self.logs = []

    def make(self, name, film="33 Days", data=CUE):
        f = self.root / film / name / f"{name}.cpr"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(data)
        return f


class RunTests(Files):
    def test_finds_the_lost_group_and_sets_the_doubtful_ones_apart(self):
        before = self.cue.read_bytes()
        r = rc.run(self.cue, self.template)
        self.assertEqual({i["track"]: i.get("unsure") for i in r["issues"]}, {
            "Clarinet I Shorts": None, "Old Idea": "Hidden in the project",
            "Cello Perf (D)": "Named like a raw take or a double"})
        self.assertIn("Unused", [i["track"] for i in r["every"]])
        self.assertEqual(rc.headline(r["issues"]), "1 to fix, 2 to check")
        self.assertEqual(r["fixes"][[i["track"] for i in r["issues"]].index("Clarinet I Shorts")]["target"],
                         "01d_WW SHORTS DRY")
        self.assertEqual([(g[1], [i["track"] for i in g[3]]) for g in cr.grouped(r["issues"])],
                         [("No group", ["Clarinet I Shorts"]), ("Check these", ["Cello Perf (D)", "Old Idea"])])
        self.assertEqual(self.cue.read_bytes(), before)

    def test_a_visible_copy_on_stereo_out_is_not_doubtful(self):
        data = GROUPS + row("Pad X", HIDDEN) + channel("Pad X", 300) + row("Pad X", SHOWN) + channel("Pad X", 300)
        r = rc.run(self.make("2m18 Two", data=data), self.template)
        self.assertEqual([(i["track"], i.get("unsure")) for i in r["issues"]], [("Pad X", None)])

    def test_in_a_process_of_its_own(self):
        with mock.patch.dict(os.environ, HOME=str(self.root)):       # its template cache goes there
            r = rc.run_apart(self.cue, self.template)
            self.assertEqual(rc.headline(r["issues"]), "1 to fix, 2 to check")
            self.assertGreater(r["cost"]["mb"], 1)
            with self.assertRaises(RuntimeError):
                rc.run_apart(self.root / "gone.cpr", self.template)


class QuietTests(Files):
    def quiet(self, runner=None, **kw):
        self.runs = []

        def run(cpr, template, background):
            self.runs.append((cpr.name, background))
            return (runner or rc.run)(cpr, template)
        return rc.QuietRouting(self.logs.append, lambda: self.template, runner=run,
                               store=self.root / "store", **kw)

    def test_one_read_per_save_and_kept_over_a_restart(self):
        q = self.quiet()
        r = q.check(self.cue)
        self.assertIs(q.check(self.cue), r)
        self.assertEqual(self.runs, [("2m17 Chase.cpr", True)])
        again = self.quiet()
        self.assertEqual([rc.headline(c["issues"]) for c in again.cues()], ["1 to fix, 2 to check"])
        self.assertTrue(again.current(again.cues()[0]))
        again.check(self.cue)
        self.assertEqual(self.runs, [])

    def test_a_new_save_or_template_makes_it_out_of_date(self):
        q = self.quiet()
        r = q.check(self.cue)
        self.cue.write_bytes(GROUPS + row("Mid Pad") + channel("Mid Pad", 11))
        self.assertFalse(q.current(r))
        self.assertEqual(q.check(self.cue)["issues"], [])
        self.template.write_bytes(TEMPLATE + b"x")
        self.assertFalse(q.current(q.cues()[0]))

    def test_a_save_while_reading_is_not_kept_but_checked_again(self):
        def slow(cpr, template):
            r = rc.run(cpr, template)
            cpr.write_bytes(CUE + b"more")
            return r
        q = self.quiet(slow)
        self.assertIsNone(q.check(self.cue))
        self.assertEqual(q.cues(), [])
        self.assertIn(self.cue, q._due)

    def test_saves_are_checked_once_after_the_writing_stops(self):
        import threading
        q = self.quiet()
        with mock.patch.object(rc, "SETTLE_SECONDS", 0.2):
            threading.Thread(target=q.run_forever, daemon=True).start()
            for _ in range(3):
                q.saved(self.cue)
                time.sleep(0.05)
            self.assertEqual(self.runs, [])
            end = time.time() + 5
            while not q.version and time.time() < end:
                time.sleep(0.02)
            time.sleep(0.3)
        self.assertEqual(self.runs, [("2m17 Chase.cpr", True)])

    def test_a_failure_or_the_switch_off_leaves_it_running(self):
        import threading
        on = [False]
        q = self.quiet(enabled=lambda: on[0])
        with mock.patch.object(rc, "SETTLE_SECONDS", 0.01):
            threading.Thread(target=q.run_forever, daemon=True).start()
            q.saved(self.cue)
            time.sleep(0.2)
            self.assertEqual(self.runs, [])
            on[0] = True
            q.saved(self.root / "gone.cpr")
            time.sleep(0.2)
            q.saved(self.cue)
            end = time.time() + 5
            while not q.version and time.time() < end:
                time.sleep(0.02)
        self.assertEqual(len(self.runs), 1)
        self.assertTrue(any("gone.cpr: not checked" in l for l in self.logs))

    def test_the_list_is_the_film_last_saved_in_cue_order(self):
        q = self.quiet()
        for i, (name, film) in enumerate([("1m01 Other", "Exalted"), ("10m2 Late", "33 Days"), ("2m9 Early", "33 Days")]):
            f = self.make(name, film)
            os.utime(f, (1e9 + i, 1e9 + i))
            q.check(f)
        self.assertEqual([Path(r["cpr"]).stem for r in q.cues()], ["2m9 Early", "10m2 Late"])


class MonitorTests(Files):
    def test_only_a_cues_own_project_counts(self):
        root = Path("/P/33 Days/2m17 Chase")
        self.assertTrue(monitor.is_cue_project(root / "2m17 Chase.cpr"))
        for p in (root / "2m17 Chase-01.cpr", root / "Auto Saves/2m17 Chase.cpr", Path("/P/Test/v17.1.cpr")):
            self.assertFalse(monitor.is_cue_project(p), p)

    def test_the_quiet_check_shows_nothing(self):
        import activity
        q = rc.QuietRouting(monitor.log, lambda: self.template, runner=lambda c, t, b: rc.run(c, t),
                            store=self.root / "store")
        state = dict(monitor.routing_state)
        with mock.patch.object(monitor, "notify") as notify, mock.patch.object(activity, "add") as add:
            q.check(self.cue)
        notify.assert_not_called()
        add.assert_not_called()
        self.assertEqual(monitor.routing_state, state)

    def test_check_routing_gives_the_same_result(self):
        with mock.patch.object(monitor, "routing_template", lambda: self.template), \
                mock.patch.object(monitor, "notify"):
            monitor.check_routing_now(self.cue)
        s = monitor.routing_state
        self.assertEqual((s["status"], s["project"], len(s["lines"])), ("issues", "2m17 Chase", 3))
        self.assertEqual(len(s["fixes"]), 3)

    def test_the_setting_keeps_the_rest_of_the_config(self):
        cfg = self.root / "config.json"
        cfg.write_text(json.dumps({"music_start_bar": 5}))
        with mock.patch.object(monitor, "DS_CONFIG_PATH", cfg):
            self.assertTrue(monitor.quiet_routing_on())
            monitor.set_quiet_routing(False)
            self.assertFalse(monitor.quiet_routing_on())
        self.assertEqual(json.loads(cfg.read_text())["music_start_bar"], 5)


if __name__ == "__main__":
    unittest.main()
