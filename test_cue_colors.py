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


class Base(unittest.TestCase):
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


class Colors(Base):
    def test_follows_the_stage_and_keeps_other_tags(self):
        a = self.make("33 Days/Film Score/1m02 City Pulse")
        self.make("33 Days/Film Score/1m02 City Pulse/Audio/1m02 inside")
        self.tags[a] = ["Red\n6", "Ask Dave\n0"]
        self.cues = [cue("1m02", "City Pulse", "st_comp")]
        c = self.colors()
        self.assertEqual(c.check(), 2)
        self.assertEqual(self.tags, {a: ["Red\n6", "Ask Dave\n0", "Composed\n4"], a.parent: ["Composed\n4"]})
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


def wav(size=20, header=None):
    return b"RIFF" + (size - 8 if header is None else header).to_bytes(4, "little") + b"WAVE" + bytes(size - 12)


class MainFolders(Base):
    def test_local(self):
        film, old = self.make("33 Days/Film Score"), self.make("33 Days/Pitch")
        self.tags[film], self.labels[film] = ["Red\n6", "Ask Dave\n0"], 6
        self.cues = []
        c = self.colors()
        self.assertEqual((c.check(), self.tags[film], self.labels[film]), (1, ["Ask Dave\n0", "Composed\n4"], 4))
        self.assertNotIn(old, self.tags)
        self.now += cc.FULL_SECONDS
        self.assertEqual(c.check(), 0)


class Dropbox(Base):
    roots = ()  # the main folders have their own test, so these count cue folders only

    def setUp(self):
        super().setUp()
        patcher = mock.patch.object(cc, "DROPBOX_ROOTS", self.roots)
        patcher.start()
        self.addCleanup(patcher.stop)

    def dropbox(self, answers=()):
        self.reports, self.moved, self.exports, self.writing, answers = [], [], [], False, iter(answers)
        def report(secret, body):
            self.reports.append(body)
            a = next(answers, {"moved": False})
            if isinstance(a, Exception):
                raise a
            return a
        c = self.colors()
        projects = lambda s: [{"id": "p1", "title": "33 Days", "dropbox_base_path": "/Film Scoring/33 Days", "cues": self.cues},
                              {"title": "LAB", "dropbox_base_path": "", "cues": self.cues},
                              {"title": "Elsewhere", "dropbox_base_path": "/Elsewhere", "cues": self.cues}]
        def locate(base):
            if base == "/Elsewhere":
                raise FileNotFoundError(base)
            return self.root / base.strip("/")
        return cc.DropboxColors(self.logs.append, locate=locate, fetch=projects, report=report, on_moved=self.moved.append,
                                on_export=lambda folder, stems: self.exports.append((folder.name, stems)),
                                writing=lambda paths: self.writing, read=c.read, write=c.write,
                                read_label=c.read_label, write_label=c.write_label, clock=c.clock)

    def settle(self, c):
        """Checks before and after the files have been still for long enough; what each changed."""
        first = c.check()
        self.now += cc.SETTLE_SECONDS
        return first, c.check()

    def watch(self, c):
        """One check, then the export watch second by second."""
        c.check()
        for _ in range(cc.EXPORT_STILL + 2):
            c.exports.look()
            self.now += cc.EXPORT_LOOK


class DropboxCues(Dropbox):
    def test_empty_folders_keep_their_look_and_filled_ones_get_the_stage(self):
        base = "Film Scoring/33 Days/"
        want = {"Scoring": "Mixing\n7", "Orchestration/Prep": "Orchestrated\n6", "Orchestration/Deliveries": "Orchestrated\n6",
                "Rec Prep": "Recorded\n3", "Mix/Prep": "Mixing\n7", "Mix/Deliveries": "Mixing\n7", "Delivery": "Delivered\n2"}
        self.assertEqual(set(want), {k[0] for k in cc.KINDS})
        full = {k: self.make(f"{base}{k}/1m02 City Pulse") for k in want}
        empty = [self.make(f"{base}{k}/1m03 Sneaking In") for k in want]
        for k, d in full.items():
            (d / "1m02 City Pulse 00_2MIX.wav").write_bytes(b"x")
        for d in empty:
            (d / ".DS_Store").write_bytes(b"x")
            (d / "Prev Versions").mkdir()
            (d / "Prev Versions/old.wav").write_bytes(b"x")
            (d / "1m02 dropped in the wrong folder.wav").write_bytes(b"x")
            self.tags[d], self.labels[d] = ["Blue\n4"], 4
        self.tags[full["Mix/Prep"]] = ["Ask Dave\n0", "Blue\n4"]  # Blueprint's label and Dmitry's own tag
        self.cues = [cue("1m02", "City Pulse", "st_mix"), cue("1m03", "Sneaking In", "st_mix")]
        self.assertEqual(self.settle(self.dropbox()), (0, 7))
        for k, d in full.items():
            self.assertEqual(self.tags[d], (["Ask Dave\n0"] if k == "Mix/Prep" else []) + [want[k]])
            self.assertEqual(self.labels[d], int(want[k][-1]))
        self.assertTrue(all((self.tags[d], self.labels[d]) == (["Blue\n4"], 4) for d in empty))

    def test_mix_prep_waits_for_the_two_mix_and_for_the_files_to_stop(self):
        d = self.make("Film Scoring/33 Days/Mix/Prep/1m02 City Pulse/V1.1")
        (d / "1m02 Drums.wav").write_bytes(b"x")
        self.cues = [cue("1m02", "City Pulse", "st_mix")]
        c = self.dropbox()
        self.assertEqual(self.settle(c), (0, 0))
        (d / "1m02 00_2MIX.wav").write_bytes(b"x")
        self.assertEqual(c.check(), 0)
        self.now += cc.SETTLE_SECONDS - 1
        (d / "1m02 Synth.wav").write_bytes(b"x")  # still exporting
        self.assertEqual(self.settle(c), (0, 1))

    def test_sent_back_loses_the_colour_and_a_restart_does_not(self):
        d = self.make("Film Scoring/33 Days/Mix/Prep/1m06 Doorstep Goodbye")
        (d / "1m06 00_2MIX.wav").write_bytes(b"x")
        self.tags[d], self.labels[d] = ["Mixing\n7"], 7
        self.cues = [cue("1m06", "Doorstep Goodbye", "st_mix")]
        self.assertEqual(self.dropbox().check(), 0)
        self.assertEqual(self.tags[d], ["Mixing\n7"])
        self.cues[0]["stage"] = "st_comp"
        self.assertEqual(self.dropbox().check(), 1)
        self.assertEqual((self.tags[d], self.labels[d]), ([], 0))

    def test_finished_export_is_reported_until_dropbox_has_it(self):
        d = self.make("Film Scoring/33 Days/Mix/Prep/EP01/1m06 E\u0301l")
        (d / "V1.1").mkdir()
        (d / "V1.1/00_2MIX.wav").write_bytes(wav(20))
        self.cues = [cue("1m06", "El", "st_comp"), cue("1m07", "Caught", "st_comp")]
        c = self.dropbox([{"moved": False, "waiting": 1}, OSError("offline"), {"moved": True}])
        c.check()
        self.assertEqual(self.reports, [])  # just seen: may still be exporting
        self.now += cc.SETTLE_SECONDS
        counts = []
        for wait in (1, cc.REPORT_RETRY, cc.REPORT_RETRY, cc.REPORT_RETRY, 0):
            c.check()
            counts.append(len(self.reports))
            self.now += wait
        self.assertEqual(counts, [1, 1, 2, 3, 3])
        self.assertEqual(self.reports[0], {"project_id": "p1", "folder": "EP01/1m06 \u00c9l",
                                           "files": [{"path": "V1.1/00_2MIX.wav", "size": 20}]})
        self.assertEqual(self.moved, ["1m06 E\u0301l"])

    def test_only_new_files_or_a_new_stage_are_reported_again(self):
        d = self.make("Film Scoring/33 Days/Mix/Prep/1m06 Doorstep")
        (d / "00_2MIX.wav").write_bytes(wav())
        self.cues = [cue("1m06", "Doorstep", "st_comp")]
        c = self.dropbox()  # DS Scoring keeps a cue set back by hand
        def later():
            self.settle(c); self.now += 3600; c.check()
            return len(self.reports)
        self.assertEqual(later(), 1)
        self.assertEqual(later(), 1)
        (d / "00_2MIX.wav").write_bytes(wav(24))
        self.assertEqual(later(), 2)
        self.cues[0]["stage"] = "st_mix"
        self.assertEqual(later(), 2)

    def test_a_stalled_export_is_not_reported(self):
        d = self.make("Film Scoring/33 Days/Mix/Prep/1m06 Doorstep")
        (d / "00_2MIX.wav").write_bytes(wav())
        (d / "Flute.wav").write_bytes(wav(header=0))  # still open in Cubase
        self.cues = [cue("1m06", "Doorstep", "st_comp")]
        c = self.dropbox()
        self.settle(c)
        self.now += 300
        c.check()
        self.assertEqual(self.reports, [])
        (d / "Flute.wav").write_bytes(wav())
        self.writing = True
        self.settle(c)
        self.assertEqual(self.reports, [])
        self.writing = False
        self.now += cc.REPORT_RETRY
        c.check()
        self.assertEqual(len(self.reports), 1)

    def test_one_notice_per_finished_export_at_any_stage(self):
        d = self.make("Film Scoring/33 Days/Mix/Prep/1m06 Doorstep")
        old = self.make("Film Scoring/33 Days/Mix/Prep/1m01 Opening")
        self.cues = [cue("1m06", "Doorstep", "st_mix"), cue("1m01", "Opening", "st_comp")]
        def put(folder, name, data=None, when=None):
            (folder / name).write_bytes(data or wav())
            os.utime(folder / name, (when or self.now,) * 2)
        put(old, "00_2MIX.wav", when=self.now - 5000)
        put(old, "Flute.wav", when=self.now - 5000)
        c = self.dropbox()
        self.watch(c)
        self.assertEqual(self.exports, [])                    # there before DS Monitor started
        put(d, "00_2MIX.wav")
        self.watch(c)
        self.assertEqual(self.exports, [])                    # a mix with no stems yet
        put(d, "Flute.wav", wav(header=0))
        self.watch(c)
        self.assertEqual(self.exports, [])                    # still being written
        put(d, "Flute.wav")
        put(d, "Sax.wav")
        self.watch(c)
        self.watch(c)
        self.assertEqual(self.exports, [("1m06 Doorstep", 2)])
        (d / "Sax.wav").rename(d / "Sax V1.1.wav")
        self.watch(c)
        self.assertEqual(len(self.exports), 1)                # renamed, not exported
        self.now += 60
        put(d, "Flute.wav")
        self.watch(c)
        self.assertEqual(len(self.exports), 2)                # exported again

    def test_the_notice_comes_seconds_after_the_files_close(self):
        """2m21's export: every file created at once, written for 65 s, closed together."""
        d = self.make("Film Scoring/33 Days/Mix/Prep/1m06 Doorstep")
        self.cues = [cue("1m06", "Doorstep", "st_mix")]
        names = ["00_2MIX.wav", "Flute.wav", "Sax.wav"]
        def write(size, header=None, names=names):
            for n in names:
                (d / n).write_bytes(wav(size, header))
                os.utime(d / n, (self.now,) * 2)
        def second():
            self.now += 1
            c.exports.look()
        c = self.dropbox()
        c.check()
        self.writing = True
        for i in range(65):
            write(100 + i, header=0)
            second()
        for _ in range(20):                                   # stalled, still open
            second()
        write(200)                                            # headers done, one file still open
        for _ in range(5):
            second()
        self.assertEqual(self.exports, [])
        self.writing = False
        write(201)
        end = self.now
        while not self.exports and self.now < end + 10:
            second()
        self.assertEqual(self.exports, [("1m06 Doorstep", 2)])
        self.assertLessEqual(self.now - end, 3)
        for _ in range(10):
            second()
        self.assertEqual(len(self.exports), 1)
        write(100, header=0, names=["Gtr.wav"])               # a second pass right after
        self.writing = True
        for _ in range(5):
            second()
        self.assertEqual(len(self.exports), 1)
        self.writing = False
        write(300, names=["Gtr.wav"])
        for _ in range(4):
            second()
        self.assertEqual(self.exports[1:], [("1m06 Doorstep", 3)])

    def test_a_quiet_folder_is_not_listed_each_second(self):
        d = self.make("Film Scoring/33 Days/Mix/Prep/1m06 Doorstep")
        self.cues = [cue("1m06", "Doorstep", "st_mix")]
        for n in ("00_2MIX.wav", "Flute.wav"):
            (d / n).write_bytes(wav())
            os.utime(d / n, (self.now - 5000,) * 2)
        c = self.dropbox()
        self.watch(c)
        with mock.patch.object(cc, "cue_files", side_effect=AssertionError("listed")):
            c.exports.look()
        self.assertEqual(self.logs, [])

    def test_when_open_files_cannot_be_checked_it_waits_and_says_so_once(self):
        d = self.make("Film Scoring/33 Days/Mix/Prep/1m06 Doorstep")
        self.cues = [cue("1m06", "Doorstep", "st_mix")]
        c = self.dropbox()
        c.exports.writing = mock.Mock(side_effect=[OSError("lsof"), OSError("lsof"), False])
        for n in ("00_2MIX.wav", "Flute.wav"):
            (d / n).write_bytes(wav())
            os.utime(d / n, (self.now,) * 2)
        self.watch(c)
        self.assertEqual((self.exports, len(self.logs)), ([], 1))
        self.now += 1
        c.exports.look()
        self.assertEqual((len(self.exports), len(self.logs)), (1, 1))

    def test_scoring_follows_the_stage_like_the_cubase_folder(self):
        d = self.make("Film Scoring/33 Days/Scoring/1m02 City Pulse")
        (d / "1m02 City Pulse V1.1.wav").write_bytes(b"x")
        self.tags[d], self.labels[d] = ["Red\n6"], 6  # DS Blueprint's label
        self.cues = [cue("1m02", "City Pulse", "st_spot")]
        c = self.dropbox()
        self.assertEqual(self.settle(c), (0, 1))
        self.assertEqual((self.tags[d], self.labels[d]), ([], 0))
        for stage in ("st_writ", "st_comp", "st_orch", "st_rec", "st_mix", "st_del", "st_writ"):
            self.cues = [cue("1m02", "City Pulse", stage)]
            name, colour = cc.TAGS[stage]
            self.assertEqual((c.check(), self.tags[d], self.labels[d]), (1, [f"{name}\n{colour}"], colour))
        self.cues = [cue("1m02", "City Pulse", "st_spot")]
        self.assertEqual((c.check(), self.tags[d], self.labels[d]), (1, [], 0))

    def test_emptied_or_omitted_loses_the_colour(self):
        d = self.make("Film Scoring/33 Days/Delivery/1m02 City Pulse")
        f = d / "final.wav"
        f.write_bytes(b"x")
        self.cues = [cue("1m02", "City Pulse", "st_spot")]  # Delivery doesn't wait for the stage
        c = self.dropbox()
        self.assertEqual(self.settle(c), (0, 1))
        f.unlink()
        self.assertEqual((c.check(), self.tags[d]), (1, []))
        f.write_bytes(b"x")
        self.assertEqual(self.settle(c), (0, 1))
        self.cues[0]["omit"] = True
        self.assertEqual((c.check(), self.tags[d], self.logs[-1]), (1, [], "[colors] Delivery/1m02 City Pulse → no colour"))


class DropboxMainFolders(Dropbox):
    roots = cc.DROPBOX_ROOTS

    def test_main_folders_have_a_fixed_colour_even_when_empty(self):
        base = "Film Scoring/33 Days/"
        want = {"Scoring": 4, "Orchestration": 6, "Orchestration/Prep": 6, "Orchestration/Copyist": 6, "Rec Prep": 3,
                "Mix": 7, "Mix/Prep": 7, "Mix/Deliveries": 7, "Delivery": 2}
        made = {k: self.make(base + k) for k in want}
        docs = self.make(base + "Documents")
        self.labels[made["Mix"]] = 4  # DS Blueprint's old colour, a label without a tag
        self.tags[made["Scoring"]] = ["Red\n6"]
        self.cues = []
        c = self.dropbox()
        self.assertEqual(c.check(), 9)
        self.assertEqual({k: self.labels[d] for k, d in made.items()}, want)
        self.assertEqual(self.tags[made["Scoring"]], ["Composed\n4"])
        self.assertNotIn(docs, self.tags)
        self.assertEqual(c.check(), 0)


class Feed(unittest.TestCase):
    def test_fetches_the_list_only_on_a_change_or_each_minute(self):
        now, version, asked, fetched = [0.0], ["a"], [], []
        feed = cc.StageFeed(fetch=lambda s: fetched.append(1) or [len(fetched)],
                            version=lambda s: asked.append(1) or version[0], clock=lambda: now[0])
        first = feed("s")
        self.assertIs(feed("s"), first)
        self.assertEqual((len(asked), len(fetched)), (1, 1))
        now[0] = cc.CHECK_SECONDS
        self.assertIs(feed("s"), first)
        self.assertEqual((len(asked), len(fetched)), (2, 1))
        feed.expire()
        version[0] = "b"
        self.assertIsNot(feed("s"), first)
        now[0] += cc.FULL_SECONDS
        feed("s")
        self.assertEqual(len(fetched), 3)

    def test_unchanged_list_skips_the_local_walk(self):
        with tempfile.TemporaryDirectory() as t, mock.patch.dict(os.environ, {"DS_MONITOR_SECRET": "s"}):
            now, projects = [0.0], [[]]
            c = cc.CueColors([Path(t)], print, fetch=lambda s: projects[0], clock=lambda: now[0])
            with mock.patch.object(c, "_check", return_value=(None, 0)) as walk:
                c.check(); c.check()
                self.assertEqual(walk.call_count, 1)
                projects[0] = []
                c.check()
                now[0] += cc.FULL_SECONDS
                c.check()
                self.assertEqual(walk.call_count, 3)


class Lsof(unittest.TestCase):
    def test_only_open_for_writing_counts(self):
        for code, out, err, want in ((0, "p1\nf9\nar\nn/a.wav\n", "", False), (1, "", "", False),
                                     (0, "p1\nf9\nar\nn/a.wav\np2\nf3\nau\nn/a.wav\n", "", True), (1, "p2\nf3\naw\nn/a.wav\n", "", True)):
            r = types.SimpleNamespace(returncode=code, stdout=out, stderr=err)
            with mock.patch.object(cc.subprocess, "run", return_value=r):
                self.assertIs(cc.being_written(["/a.wav"]), want)
        with mock.patch.object(cc.subprocess, "run", return_value=types.SimpleNamespace(returncode=1, stdout="", stderr="no")), \
                self.assertRaises(OSError):
            cc.being_written(["/a.wav"])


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
