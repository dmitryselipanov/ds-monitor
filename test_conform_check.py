"""conform_check.py: a moved cue's start, marker, video cut and planned time."""

import json
import struct
import tempfile
import unittest
from pathlib import Path

import conform_check as cc

R = 24000 / 1001
BOM = b"\x00\xef\xbb\xbf\x00\x00\x00\x01\x3f\xf0" + b"\x00" * 6


def f(tc):
    return cc.frames(tc, 24)


def video(name, tc, first=False, part=0.3, begin=0.0):
    """A video track as Cubase writes it, showing tc (within its hour) at bar 1."""
    offset = (f(tc) % 86400 + part) / R if tc else 0.0
    kind = b"\xff\xff\xff\xff\x00\x00\x00\x0cMVideoEvent\x00\x00\x00" if first else b"\x8c\x11\x3a\x7b"
    return name + BOM + b"\x00\x00\x00\x01" + kind + b"\x00\x00\x01\x3c\x00\x00" + struct.pack(">3d", begin, 1200.0, offset + begin)


def project(start, marker, *videos):
    data = b"head" + b"MRangeMarkerEvent\x00\x00\x00\x1e" + f"2m23 Night Drive {marker}".encode() + b"\x00\xef\xbb\xbf"
    data += b"\x00\x00\x00\x11MVideoTrackEvent\x00\x00"
    for i, v in enumerate(videos):
        data += video(b"Video", v, first=i == 0) + b"x" * 80
    return data + b"PArrangeSetup\x00" + b"\x00" * 6 + struct.pack(">d", f(start) / R) + b"tail"


class Base(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.cpr = self.dir / "2m23 Night Drive.cpr"

    def found(self, *args, new="02:00:19:04", old="02:33:05:23"):
        self.cpr.write_bytes(project(*args))
        got = cc.compare(cc.read_times(self.cpr, "2m23"), f(new), f(old) if old else None)
        return got and cc.describe(got)


class CompareTests(Base):
    OLD = "02:33:05:23"

    def test_reads_what_the_project_says(self):
        self.cpr.write_bytes(project("02:00:19:04", "02.00.19.04", self.OLD, "02:00:19:04"))
        self.assertEqual(cc.read_times(self.cpr, "2m23"), {
            "start": f("02:00:19:04"), "marker": f("02:00:19:04"),
            "videos": [f("00:33:05:23"), f("00:00:19:04")]})

    def test_all_agree(self):
        self.assertIsNone(self.found("02:00:19:04", "02.00.19.04", self.OLD, "02:00:19:04"))
        self.assertIsNone(self.found("02:00:19:04", "02.00.19.04"))

    def test_start_and_marker_left_at_another_time(self):
        self.assertEqual(self.found("02:00:16:18", "02.00.16.18", self.OLD, "02:00:19:04"),
                         "Project start 02:00:16:18, marker 02:00:16:18, video cut 02:00:19:04, list 02:00:19:04")

    def test_wrong_hour_and_bar_5_time_in_the_marker(self):
        self.assertIn("Project start 01:00:19:04, marker 02:00:31:04",
                      self.found("01:00:19:04", "02.00.31.04", self.OLD, "02:00:19:04"))

    def test_one_of_start_and_marker_still_old(self):
        self.assertIn("marker 02:33:05:23", self.found("02:00:19:04", "02.33.05.23", self.OLD, "02:00:19:04"))
        self.assertIn("start 02:33:05:23", self.found("02:33:05:23", "02.00.19.04", self.OLD, "02:00:19:04"))

    def test_old_cut_and_halfway_say_nothing(self):
        self.assertIsNone(self.found(self.OLD, "02.33.05.23", self.OLD))
        self.assertIsNone(self.found(self.OLD, "02.33.05.23", self.OLD, "02:00:19:04"))
        self.assertIsNone(self.found("01:00:00:00", "02.33.05.23", self.OLD, None))
        self.assertIsNone(self.found("02:20:00:01", "02.20.00.01", self.OLD))       # the list's old in is wrong

    def test_old_start_close_to_the_new_one(self):
        args = dict(new="01:14:39:01", old="01:14:18:20")
        self.assertIsNone(self.found("01:14:18:20", "01.14.18.20", "01:14:18:20", "01:14:39:01", **args))
        self.assertIsNone(self.found("01:14:39:01", "01.14.39.01", "01:14:18:20", **args))   # old video still there
        self.assertIsNone(self.found("01:14:39:01", "01.14.39.01", "01:14:18:20", "01:14:39:01", **args))

    def test_video_a_frame_off_is_fine_two_is_not(self):
        self.assertIsNone(self.found("02:00:19:04", "02.00.19.04", "02:00:19:05"))
        self.assertIsNone(self.found("02:00:19:04", "02.00.19.04", "02:00:19:03"))
        self.assertIn("video cut 02:00:19:06", self.found("02:00:19:04", "02.00.19.04", "02:00:19:06"))

    def test_untrimmed_video_and_another_scene_are_left_out(self):
        self.assertIsNone(self.found("02:00:19:04", "02.00.19.04", None, "02:41:00:00"))

    def test_video_that_begins_before_bar_1(self):
        def put(tc, begin):
            data = project("02:00:19:04", "02.00.19.04", self.OLD)
            at = data.index(b"PArrangeSetup")
            # offset - begin is what bar 1 shows, so the clip's file offset is that much smaller
            clip = video(b"Video LP", tc, begin=begin)
            self.cpr.write_bytes(data[:at] + clip + b"x" * 80 + data[at:])
            got = cc.compare(cc.read_times(self.cpr, "2m23"), f("02:00:19:04"), f(self.OLD))
            return got and cc.describe(got)
        for begin in (-0.0029, -10.0):      # a hair, as saved in a real cue; part of the film before bar 1
            self.assertIsNone(put("02:00:19:04", begin))
            self.assertIn("video cut 02:00:16:18", put("02:00:16:18", begin))

    def test_set_by_eye(self):
        self.assertEqual(self.found("02:00:19:03", "02.00.19.03", "02:00:19:03"),
                         "The project starts at 02:00:19:03, the list says 02:00:19:04. If you set it by eye, yours stands.")

    def test_unreadable_says_nothing(self):
        self.cpr.write_bytes(b"not a project" * 10)
        times = cc.read_times(self.cpr, "2m23")
        self.assertEqual(times, {"start": None, "marker": None, "videos": []})
        self.assertIsNone(cc.compare(times, f("02:00:19:04"), None))

    def test_two_marker_timecodes_are_left_out(self):
        self.cpr.write_bytes(project("02:00:19:04", "02.00.19.04") + b"2m23 Night Drive 02.00.16.18\x00")
        self.assertIsNone(cc.read_times(self.cpr, "2m23")["marker"])


class Checker(Base):
    def setUp(self):
        super().setUp()
        self.notes, self.logs = [], []
        self.row = {"cue_number": "2m23", "title": "Night Drive", "new_in": "02:00:19:04", "old_in": "02:33:05:23"}
        self.checker = self.make()

    def make(self, **kw):
        return cc.SaveCheck(self.logs.append, lambda *a: self.notes.append(a),
                            lambda pid: {"frame_rate": "23.976", "cues": [self.row]},
                            lambda p: ("2m23", None), lambda p: {"id": "p1"},
                            state_path=self.dir / "told.json", **kw)


class SaveTests(Checker):
    def save(self, *args):
        self.cpr.write_bytes(project(*args))
        return self.checker.check(self.cpr)

    def test_told_once_also_after_a_restart_and_again_when_it_comes_back(self):
        wrong = ("02:00:16:18", "02.00.16.18", "02:00:19:04")
        self.assertTrue(self.save(*wrong))
        self.save(*wrong)
        self.checker = self.make()
        self.save(*wrong)
        self.assertEqual(len(self.notes), 1)
        self.assertEqual(self.notes[0][1], "2m23 Night Drive: times differ")
        self.assertIsNone(self.save("02:00:19:04", "02.00.19.04", "02:00:19:04"))
        self.save(*wrong)
        self.assertEqual(len(self.notes), 2)

    def test_not_on_the_list_or_an_older_worker(self):
        self.row = {"cue_number": "2m23", "title": "", "in": "02:33:05:23"}
        self.assertIsNone(self.save("02:00:16:18", "02.00.16.18", "02:00:19:04"))
        self.assertEqual(self.notes, [])

    def test_a_silent_check_is_in_the_log(self):
        self.save("02:00:19:04", "02.00.19.04", "02:00:19:04")
        self.assertEqual(self.notes, [])
        self.assertIn("start 02:00:19:04, marker 02:00:19:04, list 02:00:19:04, 1 video clip(s) read", self.logs[0])
        self.assertIn("nothing to report", self.logs[1])

    def test_the_project_is_only_read(self):
        self.save("02:00:16:18", "02.00.16.18", "02:00:19:04")
        data, stat = self.cpr.read_bytes(), self.cpr.stat()
        self.checker.check(self.cpr)
        self.assertEqual((data, stat.st_mtime_ns), (self.cpr.read_bytes(), self.cpr.stat().st_mtime_ns))

    def test_saves_in_a_row_are_checked_once(self):
        import time
        self.checker = self.make(quiet=0.15)
        self.cpr.write_bytes(project("02:00:16:18", "02.00.16.18", "02:00:19:04"))
        for _ in range(4):
            self.checker.saved(self.cpr)
            time.sleep(0.03)
        self.assertEqual(self.notes, [])
        time.sleep(0.5)
        self.assertEqual(len(self.notes), 1)
        self.assertEqual(self.checker.waiting, {})

    def test_scoring_out_of_reach_is_only_logged(self):
        def fail(pid):
            raise ValueError("no answer")
        self.checker.fetch = fail
        self.checker._due(self.cpr)
        self.assertEqual(self.notes, [])
        self.assertIn("no answer", self.logs[0])


def wav(tc, off=0, bext=True):
    fmt = struct.pack("<HHIIHH", 1, 1, 48000, 144000, 3, 24)
    body = b"WAVEfmt " + struct.pack("<I", 16) + fmt
    if bext:
        body += b"bext" + struct.pack("<I", 602) + b"\x00" * 338 + struct.pack("<Q", f(tc) * 2002 + off) + b"\x00" * 256
    body += b"data" + struct.pack("<I", 6) + b"\x01" * 6
    return b"RIFF" + struct.pack("<I", len(body)) + body


class ExportTests(Checker):
    def setUp(self):
        super().setUp()
        self.stems = self.dir / "2m23 Night Drive"
        self.stems.mkdir()

    def export(self, stamp="02:00:19:04", name="02.00.19.04", **odd):
        for stem in ("00_2MIX", "Harp", "Strings"):
            data = wav(stamp, **odd) if stem == "Harp" else wav(stamp)
            (self.stems / f"2m23 Night Drive {name} {stem}.wav").write_bytes(data)
        return self.checker.check_export(self.stems, {"id": "p1"})

    def test_all_agree_with_the_project_too(self):
        self.cpr.write_bytes(project("02:00:19:04", "02.00.19.04", "02:00:19:04"))
        self.checker.projects[("2m23", None)] = self.cpr
        self.assertIsNone(self.export())
        self.assertEqual(self.notes, [])

    def test_right_names_wrong_stamps(self):
        want = "Stems stamped 02:00:16:18, names 02:00:19:04, list 02:00:19:04"
        self.assertEqual(self.export(stamp="02:00:16:18"), want)
        self.export(stamp="02:00:16:18")
        self.assertEqual(len(self.notes), 1)
        self.assertIsNone(self.export())

    def test_everything_wrong_together_is_caught_by_the_list(self):
        self.assertEqual(self.export(stamp="02:00:16:18", name="02.00.16.18"),
                         "The stems are stamped 02:00:16:18, the list says 02:00:19:04. If you set it by eye, yours stands.")

    def test_project_as_saved_differs(self):
        self.cpr.write_bytes(project("02:00:16:18", "02.00.19.04", "02:00:19:04"))
        self.checker.projects[("2m23", None)] = self.cpr
        self.assertIn("project as last saved 02:00:16:18", self.export())

    def test_one_file_differs(self):
        self.assertEqual(self.export(off=1), "1 of 3 WAVs don't agree. 2m23 Night Drive 02.00.19.04 Harp.wav is stamped "
                         "02:00:19:04 and a bit, its name says 02:00:19:04, the list says 02:00:19:04.")
        self.assertIn("Harp.wav has no start stamp", self.export(bext=False))

    def test_not_on_the_list_and_no_answer(self):
        self.row = {"cue_number": "2m23", "title": ""}
        self.assertIsNone(self.export())
        self.checker.fetch = lambda pid: 1 / 0
        self.assertEqual(self.export(stamp="02:00:16:18"), "Stems stamped 02:00:16:18, names 02:00:19:04")

    def test_other_cues_files_are_left_out(self):
        (self.stems / "2m24 Other 01.00.00.00 Harp.wav").write_bytes(wav("01:00:05:00"))
        self.assertIsNone(self.export())


if __name__ == "__main__":
    unittest.main()
