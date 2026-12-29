"""The opened cue's file is found without Spotlight, and a cue that can't be found is said so."""

import os
import tempfile
import unicodedata
import unittest
from pathlib import Path
from unittest import mock

import find_project as fp
import routing_check as rc
from test_check_project import cubase, monitor


class FindTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)

    def make(self, rel, at=1e9):
        f = self.root / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_bytes(b"x")
        os.utime(f, (at, at))
        return f

    def test_by_name_newest_without_backups_and_autosaves(self):
        cue = "33 Days/Film Score/3m39 Hunger Strike/3m39 Hunger Strike V1.1"
        old, new = self.make("Old/3m39 Hunger Strike V1.1.cpr"), self.make(cue + ".cpr", 1.1e9)
        self.make(cue + "-01.cpr", 1.2e9)
        self.make("33 Days/Film Score/3m39 Hunger Strike/Auto Saves/3m39 Hunger Strike V1.1.cpr", 1.3e9)
        self.assertEqual(fp.saved_as("3m39 Hunger Strike V1.1", [self.root]), new)
        self.assertIsNone(fp.saved_as("3m39 Hunger Strike", [self.root]))
        self.assertEqual(set(fp.projects([self.root])), {old, new})

    def test_accents(self):
        f = self.make(unicodedata.normalize("NFD", "1m01 Café") + ".cpr")
        self.assertEqual(fp.saved_as("1m01 Café", [self.root]), f)

    def test_monitor_looks_in_every_watched_folder(self):
        self.assertIs(fp.roots, monitor.ALL_WATCH_DIRS)

    def test_a_cue_not_found_is_asked_again_and_then_logged(self):
        with cubase("3m39 Hunger Strike", None):
            self.assertFalse(monitor.cue_opened("3m39 Hunger Strike", None))
        said = []
        w = rc.OpenCues(said.append, lambda: {"3m39"}, lambda n: False)
        for _ in range(w.TRIES + 3):
            w.tick()
        self.assertEqual(len(said), 1)
        self.assertIn("3m39: not checked on opening", said[0])

    def test_the_list_waits_until_its_cue_is_in_front(self):
        import types
        cpr, shown, calls = Path("/f/3m39.cpr"), [], []
        cues = rc.OpenCues(calls.append, lambda: {"3m39"}, lambda n: calls.append(n) or True)
        busy = [False]
        app = types.SimpleNamespace(open_cues=cues, panel_busy=lambda: busy[0],
                                    quiet_ready=lambda c, r, why: shown.append(c))
        warn = lambda: monitor.DSMonitorApp.warn_opened(app, cpr, {}, "3m39")
        cues.tick()
        with mock.patch.dict("sys.modules", organise_window=types.ModuleType("organise_window")):
            with cubase("2m20", None):                 # another project in front
                warn()
            self.assertEqual(shown, [])
            cues.tick()                                # so it's handed over again
            self.assertEqual(calls, ["3m39", "3m39"])
            with cubase("3m39", cpr):
                busy[0] = True                         # Fix Outputs is running
                warn()
                self.assertEqual(shown, [])
                busy[0] = False
                warn()
        self.assertEqual(shown, [cpr])
        cues.tick(), cues.tick()
        self.assertEqual(calls, ["3m39"] * 3)


if __name__ == "__main__":
    unittest.main()
