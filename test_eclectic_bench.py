"""The Eclectic test bench, run end to end against a rendering stand-in (eclectic_test/fake.py).

The stand-in can't say how Eclectic behaves; these tests check that the bench builds the
template-shaped project, exports, finds the files and reaches the right verdicts for the
behaviour the stand-in is given.
"""

import tempfile
import unittest
from pathlib import Path

from eclectic_test import audio, bench
from eclectic_test.fake import FakeEclectic

RATE, SECS = 4000, 5.0


def run_bench(**fake_opts):
    fake = FakeEclectic(rate=RATE, **fake_opts)
    tmp = Path(tempfile.mkdtemp())
    b = bench.Bench(fake.call, tmp, log=lambda m: None, rate=RATE, secs=SECS)
    b.poll = 0
    results = {r["id"]: r for r in b.run()}
    return fake, b, results, tmp


class AudioTest(unittest.TestCase):
    def test_wav_round_trip_float_and_pcm24(self):
        tmp = Path(tempfile.mkdtemp())
        l, r = audio.sine(RATE, 0.5, 100.0, 0.5)
        for bits in (32, 24):
            audio.write_wav(tmp / f"{bits}.wav", RATE, (l, r), bits)
            w = audio.read_wav(tmp / f"{bits}.wav")
            self.assertEqual((w.rate, w.bits, w.frames), (RATE, bits, len(l)))
            self.assertLess(audio.residual_db([w.chans[0]], l), -100 if bits == 32 else -60)

    def test_residual_and_fit(self):
        x = audio.sine(RATE, 0.5, 100.0, 0.5)[0]
        self.assertLess(audio.residual_db([x[:], [0.0] * len(x)], x), -140)
        g, r = audio.fit_gain([v * 2 for v in x], x)
        self.assertAlmostEqual(g, 6.02, places=2)
        self.assertLess(r, -140)
        self.assertGreater(audio.residual_db([[v / (1 + abs(v)) for v in x]], x), -30)

    def test_lag(self):
        x = audio.hits(RATE, 0.5, 0.2, 0.01, 200.0, 20.0, 0.5, 0.0, 1)[0]
        late = [0.0] * 7 + x[:-7]
        self.assertEqual(audio.lag(x, late, maxlag=20), 7)
        self.assertEqual(audio.lag(x, x, maxlag=20), 0)


class BenchTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.fake, cls.b, cls.r, cls.tmp = run_bench()

    def test_builds_the_template_chain(self):
        t = {v["name"]: v for v in self.fake.tracks.values()}
        route = {v["route"]: v["name"] for v in self.fake.tracks.values() if v["route"]}
        handle = {v["name"]: h for h, v in self.fake.tracks.items()}
        # one library folder, two roles: the folder doesn't submix, the role buses do
        self.assertEqual(t["SSS Vlns I Sus"]["parent"], handle["SSS"])
        self.assertEqual(t["SSS Vlns I Spicc"]["parent"], handle["SSS"])
        self.assertEqual(route[t["SSS Vlns I Sus"]["out"]], "07b_STR HIGH LONGS DRY")
        self.assertEqual(route[t["SSS Vlns I Spicc"]["out"]], "07d_STR SHORTS DRY")
        self.assertEqual(t["07b_STR HIGH LONGS DRY"]["type"], "Auxiliary")
        self.assertFalse(t["SSS"]["auto"])
        self.assertEqual(route[t["07b_STR HIGH LONGS DRY"]["out"]], "07b_STR HIGH LONGS SUM")
        self.assertEqual(route[t["07b_STR HIGH LONGS HALL"]["out"]], "07b_STR HIGH LONGS RVB")
        self.assertEqual(route[t["07b_STR HIGH LONGS RVB"]["out"]], "07b_STR HIGH LONGS SUM")
        self.assertEqual(route[t["07b_STR HIGH LONGS SUM"]["out"]], "07_STR ALL")
        self.assertEqual(route[t["07d_STR SHORTS SUM"]["out"]], "07_STR ALL")
        self.assertEqual(route[t["07_STR ALL"]["out"]], "00_2MIX")
        self.assertEqual({route[r] for r, _ in t["SSS Vlns I Sus"]["sends"]},
                         {"07b_STR HIGH LONGS HALL", "07b_STR HIGH LONGS ROOM"})
        self.assertEqual({route[r] for r, _ in t["SSS Vlns I Spicc"]["sends"]}, {"07d_STR SHORTS ROOM"})
        self.assertEqual(t["SF Bass Drum"]["gain"], 12.0)

    def test_verdicts(self):
        r = self.r
        for rid in ("calibration", "timing", "null_clean", "track_stem_fader", "drumbus_engaged",
                    "null_drumbus", "null_master_true", "timing_2mix", "timing_master",
                    "determinism", "tails", "format", "api_sends", "api_output", "api_regions"):
            self.assertEqual(r[rid]["status"], "pass", (rid, r[rid]["detail"]))
        self.assertIn("WITHOUT the drum bus compression", r["track_stem_bus"]["detail"])
        self.assertIn("don't add up", r["track_stems_sum_bus"]["detail"])
        self.assertIn("do NOT add up", r["null_master_off"]["detail"])
        self.assertIn("reverb comes with it", r["solo"]["detail"])
        self.assertIn("no bext", r["bwf"]["detail"])

    def test_inserts_removed_after_each_variant(self):
        t = {v["name"]: v for v in self.fake.tracks.values()}
        self.assertEqual(t["03a_BASS DRUMS DRY"]["inserts"], [])
        self.assertEqual(t["00_2MIX"]["inserts"], [])
        self.assertEqual(self.fake.tracks[1]["inserts"], [])

    def test_report_written(self):
        text = bench.report(list(self.r.values()), self.tmp, "Bench")
        self.assertIn("passed", text)
        self.assertTrue((self.tmp / "report.json").exists())


class BenchOtherBehaviourTest(unittest.TestCase):
    def test_export_ignoring_solo_is_reported(self):
        _, _, r, _ = run_bench(follow_solo=False)
        self.assertIn("IGNORES solo", r["solo"]["detail"])

    def test_refuses_a_project_with_tracks(self):
        fake = FakeEclectic(rate=RATE)
        fake.call("create_auxiliary_track", {"name": "Something"})
        b = bench.Bench(fake.call, Path(tempfile.mkdtemp()), log=lambda m: None, rate=RATE, secs=SECS)
        with self.assertRaises(RuntimeError):
            b.run()


if __name__ == "__main__":
    unittest.main()
