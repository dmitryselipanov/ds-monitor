"""The whole tool on small made-up films and stems, including inputs that are wrong on purpose."""
import csv
import json
import shutil
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import wave
from pathlib import Path

try:
    import numpy as np
    import conform_match as cm
    import test_conform_match as films
except ImportError:
    np = None
import subprocess

import bwf_check
import conform
import conform_files as cf
from test_conform_files import cubase_bwf

RATE = "23.976"
FFMPEG = shutil.which("ffmpeg")
OLD = [(1, 200, 0), (2, 150, 0), (3, 90, 0), (4, 260, 0), (5, 120, 0), (6, 300, 0), (7, 200, 0)]
NEW = [(50, 101, 0)] + OLD[:5] + [(60, 100, 0), (6, 200, 100)] + OLD[6:]     # part of shot 6 replaced
#        cue      in (frames into the act)  length
CUES = [("1m01", "Night Drive", 24, 240), ("1m02", "The Letter", 300, 336), ("1m03", "Stairs", 700, 480)]
START = cf.parse_tc("01:00:00:00", RATE)


def make_film(folder, name, parts):
    f = films.film(parts)
    pix = np.kron(f.thumbs, np.ones((1, 4, 4), np.uint8))
    wav, video = folder / f"{name}.wav", folder / f"{name}.mp4"
    x = np.repeat(np.clip(f.sound * 32767 * 2, -32767, 32767).astype("<i2"), 6)
    with wave.open(str(wav), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(48000)
        w.writeframes(x.tobytes())
    subprocess.run([FFMPEG, "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "256x192", "-r", "24000/1001",
                    "-i", "-", "-i", str(wav), "-c:v", "libx264", "-preset", "veryfast", "-pix_fmt", "yuv420p",
                    "-c:a", "aac", "-b:a", "160k", str(video)], input=pix.tobytes(), check=True)
    return str(video), str(wav)


@unittest.skipUnless(np is not None and FFMPEG, "needs numpy and ffmpeg")
class WholeJobTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.films = Path(tempfile.mkdtemp())
        cls.old = make_film(cls.films, "act 1", OLD)
        cls.new = make_film(cls.films, "new cut", NEW)
        cls.job = cls.new_job()                                        # read once, matched per test

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.films)

    @classmethod
    def new_job(cls, cues=None, stems=None):
        job = conform.Job("Film", FFMPEG)
        job.setup([cls.old], cls.new, cues or cls.rows(), str(stems or cls.films))
        return job

    @staticmethod
    def rows():
        return [{"number": n, "title": t, "in": cf.format_tc(START + a, RATE), "out": cf.format_tc(START + a + d, RATE),
                 "id": "cue-" + n, "version": "v-" + n} for n, t, a, d in CUES]

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.stems = self.tmp / "Prep"
        for n, t, a, d in CUES:
            folder = self.stems / f"{n} {t}"
            folder.mkdir(parents=True)
            samples = cf.frames_to_samples(START + a, RATE)
            for i, part in enumerate(("00_2MIX", "Piano", "Strings")):
                name = f"{n} {t} {cf.format_tc(START + a, RATE, '.')} {part}.wav"
                (folder / name).write_bytes(cubase_bwf(samples, title=part, seconds=d // 24, seed=i + 3))
        # Start every test from the read films, with fresh decisions.
        self.job.stems_root = self.stems
        self.job.cues = [self.job._cue(r) for r in self.rows()]
        self.job.step = 2
        for cut in (*self.job.old, self.job.new):
            cut.readings, cut.burnt, cut.final, cut.start, cut.problem = {}, None, "", None, ""

    def confirm(self, old=START, new=cf.parse_tc("00:59:50:00", RATE), final=None):
        self.job.final_start(cf.format_tc(new if final is None else final, RATE))
        for i, start in ((0, old), (1, new)):
            for index in self.job.cut(i).places():
                self.job.read_timecode(i, index, cf.format_tc(start + index, RATE))

    def reasons(self, number):
        return " | ".join(self.job.reasons(self.job.cue(number)))

    def contents(self):
        return {p: p.read_bytes() for p in self.stems.rglob("*") if p.is_file()}

    def test_from_films_to_checked_copies(self):
        before = self.contents()
        self.confirm()
        self.job.match()
        self.assertEqual(self.reasons("1m01"), "")
        self.assertEqual(self.reasons("1m02"), "")
        self.assertIn("picture changed inside", self.reasons("1m03"))
        for n in ("1m01", "1m02"):
            self.job.approve(n, 3)
        with self.assertRaisesRegex(conform.Problem, "type its new timecode exactly"):
            self.job.approve("1m03", 3)
        right = cf.format_tc(cf.parse_tc("00:59:50:00", RATE) + 101 + 700, RATE)
        with self.assertRaises(conform.Problem):
            self.job.approve("1m03", 3, cf.format_tc(cf.parse_tc(right, RATE) + 1, RATE))
        self.job.approve("1m03", 3, right)
        out = self.job.write(str(self.tmp))
        self.assertEqual(self.contents(), before)
        self.assertEqual([c.failed for c in self.job.cues], ["", "", ""])
        copies = sorted(out.rglob("*.wav"))
        self.assertEqual(len(copies), 9)
        for p in copies:
            info = bwf_check.parse_wav(p.read_bytes())
            self.assertEqual(bwf_check.check_stamp(p.name, info, RATE).status, "PASS")
        self.assertTrue((out / "1m03 Stairs" / f"1m03 Stairs {right.replace(':', '.')} Piano.wav").is_file())
        report = (out / "Report.txt").read_text()
        self.assertIn("approved by hand although: the picture changed inside", report)
        self.assertIn("haven't been opened in Pro Tools", report)
        with open(out / "Files.csv", newline="") as f:
            rows = list(csv.DictReader(f))
        self.assertEqual([r["result"] for r in rows], ["OK"] * 9)

        sent = []
        self.job.update_scoring(lambda path, body: sent.append(body) or {"updated": body["cue_id"] != "cue-1m02",
                                                                          "reason": "changed in DS Scoring"})
        self.assertEqual([c.scoring for c in self.job.cues],
                         ["updated", "not updated: changed in DS Scoring", "updated"])
        self.assertEqual(sent[2]["new_in"], right)
        self.assertEqual(cf.parse_tc(sent[2]["new_out"], RATE) - cf.parse_tc(right, RATE), 480)

    def test_wrong_start_typed(self):
        self.confirm()
        cut, places = self.job.cut(1), self.job.cut(1).places()
        self.job.read_timecode(1, places[1], cf.format_tc(START + places[1], RATE))
        self.assertIsNone(cut.start)
        self.assertIn("don't belong to one start", cut.problem)
        with self.assertRaisesRegex(conform.Problem, "three timecodes"):
            self.job.match()
        for bad in ("01:00:00:24", "nonsense"):
            self.job.read_timecode(1, places[1], bad)
            self.assertIsNone(cut.start)

    def test_burnt_in_numbers_an_hour_below_the_finished_film(self):
        self.confirm(new=0, final=START)
        self.assertEqual(self.job.new.start, START)
        self.job.match()
        self.assertEqual(self.job.new_in(self.job.cue("1m01")), START + 101 + 24)
        self.job.approve("1m01", 3)
        out = self.job.write(str(self.tmp))
        name = f"1m01 Night Drive {cf.format_tc(START + 125, RATE, '.')} Piano.wav"
        copy = out / "1m01 Night Drive" / name
        self.assertEqual(bwf_check.check_stamp(name, bwf_check.parse_wav(copy.read_bytes()), RATE).status, "PASS")
        report = (out / "Report.txt").read_text()
        self.assertIn("burnt-in numbers start at 00:00:00:00", report)
        self.assertIn("01:00:00:00", report)

    def test_start_of_the_finished_film_is_always_asked(self):
        self.confirm()
        for text in ("", "01:00:00:01", "01:00:00:24", "1 hour"):
            self.job.final_start(text)
            self.assertIsNone(self.job.new.start, text)
            with self.assertRaises(conform.Problem):
                self.job.match()
        self.assertTrue(self.job.new.problem)
        self.job.final_start("00:59:50:00")
        self.assertEqual(self.job.new.start, self.job.new.burnt)

    def test_wrong_hour_for_the_old_cut(self):
        self.confirm(old=cf.parse_tc("02:00:00:00", RATE))
        self.job.match()
        for n, *_ in CUES:
            self.assertIn("no old cut covers", self.reasons(n))
            with self.assertRaises(conform.Problem):
                self.job.approve(n, 3)

    def test_file_disagrees_with_its_burnt_in_numbers(self):
        self.job.new.film.embedded_tc = "00:59:50:01"
        self.addCleanup(setattr, self.job.new.film, "embedded_tc", None)
        self.confirm()
        self.assertIn("the file itself says", self.job.new.problem)
        self.assertIsNone(self.job.new.start)

    def test_missing_extra_and_unstamped_stems(self):
        folder = self.stems / "1m01 Night Drive"
        (next(folder.glob("*Piano.wav"))).unlink()
        next((self.stems / "1m02 The Letter").glob("*Piano.wav")).write_bytes(
            cubase_bwf(0, bext=False, xml=False, seconds=14))
        self.confirm()
        self.job.match()
        self.assertEqual(self.reasons("1m01"), "")
        with self.assertRaisesRegex(conform.Problem, "2 WAV files, not 3"):
            self.job.approve("1m01", 3)
        self.assertIn("no broadcast stamp", self.reasons("1m02"))
        with self.assertRaises(conform.Problem):
            self.job.approve("1m02", 3)

    def test_nothing_is_left_behind_when_a_cue_fails(self):
        self.confirm()
        self.job.match()
        self.job.approve("1m01", 3)
        self.job.approve("1m02", 3)
        p = next((self.stems / "1m01 Night Drive").glob("*Piano.wav"))
        data = bytearray(p.read_bytes())
        data[-3000] ^= 1
        p.write_bytes(data)
        out = self.job.write(str(self.tmp))
        self.assertEqual([d.name for d in out.iterdir() if d.is_dir()], ["1m02 The Letter"])
        self.assertIn("changed since", self.job.cue("1m01").failed)
        self.assertIn("changed since", (out / "Report.txt").read_text())

    def test_duplicate_cues_bad_times_and_odd_folders(self):
        rows = self.rows()
        rows[1]["out"] = rows[1]["in"]
        rows[2]["in"] = "01:00:29:4"
        (self.stems / "9m99 Other").mkdir()
        self.job.cues = [self.job._cue(r) for r in rows]
        self.confirm()
        self.job.match()
        self.assertIn("out time", self.reasons("1m02"))
        self.assertIn("can't be used", self.reasons("1m03"))
        self.assertEqual(self.job.skipped_folders, ["9m99 Other"])

    def test_page_is_only_for_its_own_key_and_address(self):
        server = conform.Server(self.job)
        threading.Thread(target=server.http.serve_forever, daemon=True).start()
        self.addCleanup(server.http.shutdown)
        base = f"http://127.0.0.1:{server.port}"

        def get(url, **headers):
            try:
                with urllib.request.urlopen(urllib.request.Request(url, headers=headers), timeout=10) as r:
                    return r.status, r.read()
            except urllib.error.HTTPError as e:
                return e.code, e.read()
        self.assertEqual(get(base + "/state")[0], 403)
        self.assertEqual(get(server.url.replace("/?", "/state?"), Origin="http://evil.example")[0], 403)
        self.assertEqual(get(server.url.replace("/?", "/state?"), Host="evil.example")[0], 403)
        code, body = get(server.url.replace("/?", "/state?"))
        self.assertEqual((code, json.loads(body)["step"]), (200, 2))
        self.assertIn(b"Conform to New Cut", get(server.url)[1])
        code, body = get(server.url.replace("/?", "/frame?film=1&index=500&"))
        self.assertEqual((code, body[:2]), (200, b"\xff\xd8"))


if __name__ == "__main__":
    unittest.main()
