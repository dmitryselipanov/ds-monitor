"""Synthetic films: every shot is a different moving pattern, with sound that follows the cuts."""
import shutil
import subprocess
import tempfile
import unittest
from fractions import Fraction
from pathlib import Path

try:
    import numpy as np
    import conform_match as cm
except ImportError:                       # numpy is only needed for this tool
    np = cm = None

RATE = "23.976"
FFMPEG = shutil.which("ffmpeg")


def shot(seed, frames, start=0):
    """A drifting pattern with some detail; `start` continues the same shot later on."""
    rng = np.random.default_rng(seed)
    big = np.kron(rng.integers(0, 255, (14, 40)), np.ones((6, 6))).astype(np.float32)
    big = (big + np.roll(big, 1, 0) + np.roll(big, 1, 1) + np.roll(big, 2, 1)) / 4
    speed = rng.uniform(0.4, 1.2)
    out = np.empty((frames, 48, 64), np.float32)
    for i in range(frames):
        x = (i + start) * speed
        k, f = int(x) % 150, x % 1
        out[i] = big[4:52, k:k + 64] * (1 - f) + big[4:52, k + 1:k + 65] * f
    return np.clip(out, 0, 255).astype(np.uint8)


def noise(seed, frames, start=0):
    """Speech-like sound belonging to a shot, exact to the sample at any frame count."""
    spf = Fraction(8000) / cm.RATES[RATE][1]
    n0, n1 = round(start * spf), round((start + frames) * spf)
    rng = np.random.default_rng(seed + 1000)
    x = rng.standard_normal(round(4000 * spf)).astype(np.float32)
    x = np.convolve(x, np.ones(6, np.float32) / 6, "same")
    x *= np.repeat(rng.uniform(0.05, 1, len(x) // 800 + 1), 800)[:len(x)]
    return x[n0:n1] * 0.1


def film(parts, start="01:00:00:00"):
    """parts: [(shot seed, frames, first frame within the shot)]"""
    thumbs = np.concatenate([shot(*p) for p in parts])
    total = round(len(thumbs) * Fraction(8000) / cm.RATES[RATE][1])
    sound = np.concatenate([noise(*p) for p in parts])
    sound = np.pad(sound, (0, max(0, total - len(sound))))[:total]
    f = cm.Film(Path("film"), thumbs, Fraction(0), sound=sound, lag_known=True)
    return f


OLD = [(1, 200, 0), (2, 150, 0), (3, 90, 0), (4, 260, 0), (5, 120, 0), (6, 300, 0), (7, 200, 0)]


@unittest.skipIf(np is None, "numpy not installed")
class MatchTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.old = film(OLD)
        cls.pic = cm.Picture.of(cls.old.thumbs)

    def match(self, new_parts, a=230, b=900, change=None, old=None, pic=None):
        new = film(new_parts)
        if change:
            change(new)
        return cm.match_cue(old or self.old, pic or self.pic, new, cm.Picture.of(new.thumbs),
                            cm.SoundIndex(new.sound) if new.sound is not None else None, a, b, RATE)

    def test_moved(self):
        r = self.match([(50, 333, 0)] + OLD + [(51, 200, 0)])
        self.assertEqual((r.offset, r.kind, r.reasons), (333, "moved", []))
        self.assertLess(abs(r.sound_vs_picture), 0.05)

    def test_moved_earlier_and_regraded_with_a_number_burnt_in(self):
        def regrade(new):
            x = new.thumbs * 0.7 + 20
            x[:, 38:42, 24:40] = 255
            new.thumbs = x.astype(np.uint8)
        r = self.match([(1, 77, 123)] + OLD[1:] + [(52, 200, 0)], change=regrade)
        self.assertEqual((r.offset, r.reasons), (-123, []))

    def test_slow_scene_found_at_the_exact_frame(self):
        # One long, almost still shot: neighbouring offsets look nearly the same.
        def slow(n, start=0):
            x = shot(33, 1)[0].astype(np.float32)
            y = np.roll(x, 3, 1)
            mix = 0.5 - 0.5 * np.cos((np.arange(n) + start)[:, None, None] / 260)
            return (x * (1 - mix) + y * mix).astype(np.uint8)

        def put(f, at):
            f.thumbs[at:at + 700] = slow(700)
        old, new = film([(33, 700, 0), (34, 300, 0)]), [(50, 91, 0), (33, 700, 0), (34, 300, 0)]
        put(old, 0)
        r = self.match(new, 10, 960, change=lambda n: put(n, 91), old=old, pic=cm.Picture.of(old.thumbs))
        self.assertEqual((r.offset, r.kind), (91, "moved"))

    def test_shot_replaced(self):
        r = self.match([(50, 100, 0)] + OLD[:3] + [(60, 260, 0)] + OLD[4:])
        self.assertEqual((r.offset, r.kind), (100, "shots"))
        self.assertIn("picture changed inside", r.reasons[0])
        self.assertTrue(r.releasable)

    def test_length_changed_inside(self):
        for cut in (1, 2, 24, 60):
            with self.subTest(cut):
                r = self.match([(50, 100, 0)] + OLD[:3] + [(4, 260 - cut, 0)] + OLD[4:])
                self.assertFalse(r.ok)
                self.assertFalse(r.releasable, r.reasons)

    def test_one_frame_trimmed_near_the_end(self):
        r = self.match([(50, 100, 0)] + OLD[:5] + [(6, 21, 0), (6, 278, 22)] + OLD[6:], 230, 900)
        self.assertEqual(r.kind, "length")
        self.assertFalse(r.releasable, r.reasons)

    def test_sound_moved_by_one_frame_only(self):
        def slip(new):
            new.sound = np.roll(new.sound, 334)
        r = self.match([(50, 333, 0)] + OLD, change=slip)
        self.assertIn("sound and picture disagree by +1.00", r.reasons[0])
        self.assertFalse(r.releasable)

    def test_picture_moved_by_one_frame_only(self):
        def slip(new):
            new.thumbs = np.roll(new.thumbs, 1, 0)
        r = self.match([(50, 333, 0)] + OLD, change=slip)
        self.assertIn("disagree by -1.00", r.reasons[0])

    def test_repeated_scene(self):
        r = self.match([(50, 333, 0)] + OLD + [(51, 200, 0)] + OLD)
        self.assertIn("more than once", " ".join(r.reasons))
        self.assertFalse(r.releasable)

    def test_wrong_film(self):
        r = self.match([(70 + i, 250, 0) for i in range(8)])
        self.assertIn("isn't in the new cut", r.reasons[0])
        self.assertIsNone(r.offset)

    def test_wrong_old_cut(self):
        # The "old cut" given has a trim inside the cue that the new film doesn't share.
        other = film(OLD[:3] + [(4, 252, 0)] + OLD[4:])
        r = self.match([(50, 333, 0)] + OLD, old=other, pic=cm.Picture.of(other.thumbs), b=890)
        self.assertFalse(r.ok)
        self.assertFalse(r.releasable)

    def test_still_picture_cant_give_the_exact_frame(self):
        still = np.repeat(shot(9, 1), 400, 0)

        def freeze(f, at):
            f.thumbs[at:at + 400] = still
        old = film([(80, 400, 0), (81, 400, 0), (82, 400, 0)])
        freeze(old, 400)
        r = self.match([(50, 100, 0), (80, 400, 0), (81, 400, 0), (82, 400, 0)], 420, 780,
                       change=lambda n: freeze(n, 500), old=old, pic=cm.Picture.of(old.thumbs))
        self.assertIn("exact frame", " ".join(r.reasons))
        self.assertFalse(r.releasable)

        def freeze_and_mute(n):
            freeze(n, 500)
            n.sound = n.sound * 0
        r = self.match([(50, 100, 0), (80, 400, 0), (81, 400, 0), (82, 400, 0)], 420, 780,
                       change=freeze_and_mute, old=old, pic=cm.Picture.of(old.thumbs))
        self.assertFalse(r.releasable)

    def test_old_video_without_sound(self):
        def reel(offsets):
            out = [cm.Result(offset=5, kind="moved", sound_vs_picture=x) for x in offsets]
            return cm.judge_reel(out), [r.ok for r in out]
        self.assertEqual(reel([0.31, 0.31, 0.30, 0.32]), (0.31, [True] * 4))
        self.assertEqual(reel([0.31, 0.31, 0.30, 1.31])[1], [True, True, True, False])
        self.assertEqual(reel([0.31, 0.31]), (None, [False] * 2))         # too few to be sure
        self.assertEqual(reel([1.0, 1.0, 1.0]), (None, [False] * 3))      # a whole frame isn't an offset

    def test_silent_film(self):
        def mute(new):
            new.sound = new.sound * 0
        r = self.match([(50, 333, 0)] + OLD, change=mute)
        self.assertIn("not enough matching sound", r.reasons[0])
        self.assertTrue(r.releasable)

    def test_outside_the_old_cut(self):
        self.assertIn("doesn't lie inside", self.match(OLD, 1310, 1400).reasons[0])
        self.assertIn("doesn't lie inside", self.match(OLD, -5, 400).reasons[0])

    def test_running_past_the_end_of_the_old_cut(self):
        r = self.match([(50, 333, 0)] + OLD + [(51, 200, 0)], 900, 1400)
        self.assertEqual((r.offset, r.releasable), (333, True))
        self.assertIn("past the end", r.reasons[0])

    def test_sound_file_offset_against_its_own_video(self):
        own = self.old.sound
        lag, known = cm.sound_lag(np.roll(own, 100), own, RATE)
        self.assertTrue(known)
        self.assertAlmostEqual(lag, 100 / 333.667, places=2)


@unittest.skipUnless(np is not None and FFMPEG, "needs numpy and ffmpeg")
class VideoTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)

    def video(self, name, rate="24000/1001", codec=("-c:v", "libx264", "-g", "48", "-bf", "2"), extra=()):
        frames = np.kron(np.concatenate([shot(1, 60), shot(2, 60)]), np.ones((1, 4, 4), np.uint8))
        out = self.tmp / name
        run = subprocess.run([FFMPEG, "-v", "error", "-f", "rawvideo", "-pix_fmt", "gray", "-s", "256x192",
                              "-r", rate, "-i", "-", *codec, "-pix_fmt", "yuv420p", *extra, str(out)],
                             input=frames.tobytes(), capture_output=True)
        self.assertEqual(run.returncode, 0, run.stderr)
        return out

    def test_every_frame_is_read_and_found_again(self):
        path = self.video("a.mp4", extra=("-timecode", "01:00:00:00"))
        f = cm.read_film(FFMPEG, path, RATE, self.tmp / "a.npy")
        self.assertEqual(f.count, 120)
        self.assertEqual(f.embedded_tc, "01:00:00:00")
        for i in (0, 1, 47, 48, 59, 60, 61, 119):
            self.assertTrue(cm.grab_frame(FFMPEG, f, i, RATE).startswith(b"\xff\xd8"))
        with self.assertRaises(cm.MatchError):
            cm.grab_frame(FFMPEG, f, 120, RATE)

    def test_other_frame_rate_is_refused(self):
        for rate in ("24", "25"):
            with self.assertRaisesRegex(cm.MatchError, "isn't 23.976"):
                cm.read_film(FFMPEG, self.video(f"{rate}.mp4", rate), RATE, self.tmp / "b.npy")

    def test_missing_frames_are_refused(self):
        path = self.video("gap.mp4", extra=("-vf", "select='not(eq(n\\,70))'", "-vsync", "vfr"))
        with self.assertRaisesRegex(cm.MatchError, "isn't 23.976"):
            cm.read_film(FFMPEG, path, RATE, self.tmp / "c.npy")


if __name__ == "__main__":
    unittest.main()
