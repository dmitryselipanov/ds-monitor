"""Finder stage tags on cue folders (cue_colors.py)."""

import os
import plistlib
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

import cue_colors as cc


def cue(number, title, stage, episode=None, omit=False):
    return {"cue_number": number, "title": title, "stage": stage, "episode": episode, "omit": omit}


class Colors(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        patch = mock.patch.dict(os.environ, {"DS_MONITOR_SECRET": "s"})
        patch.start()
        self.addCleanup(patch.stop)
        self.tags, self.labels, self.logs, self.reads, self.now = {}, {}, [], [], 1000.0
        self.cues = []

    def make(self, path):
        d = self.root / path
        d.mkdir(parents=True)
        return d

    def colors(self, title="33 Days", fetch=None):
        def read(p):
            self.reads.append(p)
            return list(self.tags.get(p, []))
        return cc.CueColors([self.root], self.logs.append,
                            fetch=fetch or (lambda s: [{"title": title, "cubase_folder_name": "", "cues": self.cues}]),
                            read=read, write=lambda p, t: self.tags.__setitem__(p, t), 
                            read_label=lambda p: self.labels.get(p, 0), write_label=self.labels.__setitem__,
                            clock=lambda: self.now)

    def test_follows_the_stage_and_keeps_other_tags(self):
        a = self.make("33 Days/Film Score/1m02 City Pulse")
        self.make("33 Days/Film Score/1m02 City Pulse/Audio/1m02 inside")
        self.tags[a] = ["Red\n6", "Ask Dave\n0"]
        self.cues = [cue("1m02", "City Pulse", "st_comp")]
        c = self.colors()
        self.assertEqual(c.check(), 1)
        self.assertEqual(self.tags, {a: ["Red\n6", "Ask Dave\n0", "Composed\n4"]})
        self.cues[0]["stage"] = "st_mix"
        c.check()
        self.assertEqual(self.tags[a], ["Red\n6", "Ask Dave\n0", "Mixing\n7"])
        self.cues[0]["omit"] = True
        c.check()
        self.assertEqual(self.tags[a], ["Red\n6", "Ask Dave\n0"])

    def test_label_colour_is_set_with_the_tag_and_repaired_when_missing(self):
        a = self.make("33 Days/1m02 City Pulse")
        self.tags[a] = ["Red\n6", "Mixing\n7"]  # tagged before labels were written
        self.cues = [cue("1m02", "City Pulse", "st_mix")]
        c = self.colors()
        self.assertEqual((c.check(), self.labels[a], c.check()), (1, 7, 0))
        self.cues[0]["omit"] = True
        c.check()
        self.assertEqual((self.tags[a], self.labels[a]), (["Red\n6"], 6))

    def test_spotting_has_no_colour_and_an_old_scheme_is_recoloured(self):
        a, b = self.make("33 Days/1m01 Opening"), self.make("33 Days/1m02 City Pulse")
        self.tags, self.labels = {a: ["Spotting\n1"], b: ["Composed\n5"]}, {a: 1, b: 5}
        self.cues = [cue("1m01", "Opening", "st_spot"), cue("1m02", "City Pulse", "st_comp")]
        self.assertEqual(self.colors().check(), 2)
        self.assertEqual((self.tags, self.labels), ({a: [], b: ["Composed\n4"]}, {a: 0, b: 4}))

    def test_unchanged_folders_are_read_again_only_every_half_hour(self):
        a = self.make("33 Days/1m01 Opening")
        self.cues = [cue("1m01", "Opening", "st_comp")]
        c = self.colors()
        c.check(); c.check()
        self.assertEqual(len(self.reads), 1)
        self.tags[a] = []  # removed by hand
        self.now += cc.RECHECK_SECONDS
        c.check()
        self.assertEqual(self.tags[a], ["Composed\n4"])

    def test_shared_numbers_need_the_episode_or_title(self):
        one, two = self.make("Show/EP01/1m01 Open"), self.make("Show/EP02/1m01 Open")
        loose = self.make("Show/1m01 Something")
        self.cues = [cue("1m01", "Open", "st_writ", 1), cue("1m01", "Open", "st_del", 2)]
        self.colors("Show").check()
        self.assertEqual(self.tags, {one: ["Writing\n1"], two: ["Delivered\n2"]})
        self.assertNotIn(loose, self.tags)

    def test_similar_numbers_and_other_projects_are_left_alone(self):
        self.make("33 Days/1m10 Ten"); self.make("33 Days Old/1m1 One"); self.make("33 Days/Video:Temp:Dx")
        self.cues = [cue("1m1", "One", "st_mix")]
        self.assertEqual(self.colors().check(), 0)

    def test_offline_or_unreadable_changes_nothing_and_logs_once(self):
        self.make("33 Days/1m01 Opening")
        def down(_):
            raise OSError("offline")
        c = self.colors(fetch=down)
        c.check(); c.check()
        self.assertEqual((self.tags, len(self.logs)), ({}, 1))
        self.cues = [cue("1m01", "Opening", "st_new")]
        self.assertEqual(self.colors().check(), 0)


class Xattr(unittest.TestCase):
    def run_with(self, code, out="", err=""):
        return mock.patch.object(cc, "_xattr", return_value=types.SimpleNamespace(returncode=code, stdout=out, stderr=err))

    def test_reads_what_macos_stores(self):
        blob = plistlib.dumps(["Mixing\n7"], fmt=plistlib.FMT_BINARY).hex(" ")
        with self.run_with(0, blob):
            self.assertEqual(cc.read_tags(Path("/x")), ["Mixing\n7"])
        with self.run_with(1, err="xattr: /x: No such xattr: " + cc.TAG_KEY):
            self.assertEqual(cc.read_tags(Path("/x")), [])
        with self.run_with(1, err="Operation not permitted"), self.assertRaises(OSError):
            cc.read_tags(Path("/x"))

    def test_label_keeps_the_rest_of_the_finder_info(self):
        store = {"v": bytes(8) + b"\x40\x04" + b"\x01" * 22}

        def fake(*a):
            if a[0] == "-px":
                return types.SimpleNamespace(returncode=0 if store["v"] else 1, stdout=(store["v"] or b"").hex(" "),
                                             stderr="No such xattr: x")
            store["v"] = bytes.fromhex(a[2]) if a[0] == "-wx" else None
            return types.SimpleNamespace(returncode=0, stdout="", stderr="")
        with mock.patch.object(cc, "_xattr", side_effect=fake):
            cc.write_label(Path("/x"), 7)
            self.assertEqual(store["v"], bytes(8) + b"\x40\x0e" + b"\x01" * 22)
            self.assertEqual(cc.read_label(Path("/x")), 7)
            store["v"] = None
            cc.write_label(Path("/x"), 4)
            self.assertEqual(store["v"], bytes(9) + b"\x08" + bytes(22))
            cc.write_label(Path("/x"), 0)
            self.assertIsNone(store["v"])


if __name__ == "__main__":
    unittest.main()
