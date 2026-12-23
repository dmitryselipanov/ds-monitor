import os
import shutil
import struct
import tempfile
import unittest
from pathlib import Path

import bwf_check
import conform_files as cf

RATE = "23.976"
OLD, NEW = cf.parse_tc("01:14:18:20", RATE), cf.parse_tc("01:14:23:10", RATE)
FFMPEG = shutil.which("ffmpeg")


def ixml(samples, title="00_2MIX", speed="24000/1001", drop=0, extra=""):
    """The layout Cubase 15.0.30 writes (tabs, CRLF, padded to an even length)."""
    def attr(name, kind, value):
        return (f"\t\t\t<ATTR>\r\n\t\t\t\t<FLAGS>2</FLAGS>\r\n\t\t\t\t<NAME>{name}</NAME>\r\n"
                f"\t\t\t\t<TYPE>{kind}</TYPE>\r\n\t\t\t\t<VALUE>{value}</VALUE>\r\n\t\t\t</ATTR>\r\n")
    text = ('<?xml version="1.0" encoding="UTF-8"?>\r\n<BWFXML>\r\n\t<BEXT>\r\n'
            "\t\t<BWF_CODING_HISTORY>A=PCM,F=48000,W=24,M=stereo,T=Cubase\r</BWF_CODING_HISTORY>\r\n"
            "\t\t<BWF_ORIGINATION_DATE>2026-12-17</BWF_ORIGINATION_DATE>\r\n"
            f"\t\t<BWF_TIME_REFERENCE_HIGH>{samples >> 32}</BWF_TIME_REFERENCE_HIGH>\r\n"
            f"\t\t<BWF_TIME_REFERENCE_LOW>{samples & 0xFFFFFFFF}</BWF_TIME_REFERENCE_LOW>\r\n"
            "\t\t<BWF_UMID>70D97EF179234ED5837010C0DD91C899</BWF_UMID>\r\n\t</BEXT>\r\n"
            f"\t<PROJECT>1m07 Night Drive</PROJECT>\r\n{extra}\t<SPEED>\r\n\t\t<MASTER_SPEED>{speed}</MASTER_SPEED>\r\n"
            "\t</SPEED>\r\n\t<STEINBERG>\r\n\t\t<ATTR_LIST>\r\n"
            + attr("MediaDropFrames", "int", drop) + attr("MediaDuration", "float", "19991.72786")
            + attr("MediaStartTime", "float", cf.seconds_text(samples)) + attr("MediaTrackTitle", "string", title)
            + "\t\t</ATTR_LIST>\r\n\t</STEINBERG>\r\n</BWFXML>\r\n").encode()
    return text + b" " * (len(text) & 1)


def chunk(cid, body):
    return cid + struct.pack("<I", len(body)) + body + b"\0" * (len(body) & 1)


def cubase_bwf(samples, *, title="00_2MIX", seconds=1, sr=48000, bits=24, bext=True, xml=None,
               extra=b"", riff=b"RIFF", seed=7, desc=b"Cubase"):
    """JUNK, bext, Fake, fmt, data, iXML: the chunks of a real Cubase 15 export."""
    b = bytearray(802)
    b[:len(desc)] = desc
    b[256:262] = b"Cubase"
    struct.pack_into("<Q", b, 338, samples)
    struct.pack_into("<H", b, 346, 2)
    align = 2 * bits // 8
    audio = bytes((i * seed * 31 + i // 251) & 0xFF for i in range(sr * seconds * align))
    body = b"WAVE" + chunk(b"JUNK", bytes(28))
    if bext:
        body += chunk(b"bext", bytes(b))
    body += chunk(b"Fake", bytes(2)) + chunk(b"fmt ", struct.pack("<HHIIHH", 1, 2, sr, sr * align, align, bits))
    body += chunk(b"data", audio)
    if xml is not False:
        body += chunk(b"iXML", ixml(samples, title) if xml is None else xml)
    body += extra
    return riff + struct.pack("<I", len(body)) + body


class Case(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.tmp)
        self.folder = self.tmp / "Prep" / "1m07 Night Drive"
        self.folder.mkdir(parents=True)
        self.samples = cf.frames_to_samples(OLD, RATE)

    def stem(self, part, tc="01.14.18.20", data=None, version="", **kw):
        p = self.folder / f"1m07 Night Drive{version} {tc} {part}.wav"
        p.write_bytes(data if data is not None else cubase_bwf(self.samples, title=part, **kw))
        return p

    def good_cue(self):
        self.stem("00_2MIX")
        self.stem("06a_PIANO DRY", seed=11)
        self.stem("PRIM Flute", seed=13)
        (self.folder / "1m07 Night Drive 01.14.18.20 Midi.midi").write_bytes(b"MThd\0\0\0\6\0\1\0\1\1\xe0MTrk\0\0\0\4\0\xff\x2f\0")

    def scan(self):
        return cf.scan_cue(self.folder, "1m07", OLD, RATE)

    def write(self, new=NEW, ffmpeg=None):
        cue = self.scan()
        self.assertEqual(cue.problems, [])
        cf.freeze(cue)
        out = self.tmp / "New"
        out.mkdir(exist_ok=True)
        return cf.write_cue(cue, OLD, new, RATE, out, ffmpeg), out / "1m07 Night Drive"

    def assertHeld(self, text):
        problems = " | ".join(self.scan().problems)
        self.assertIn(text, problems)


class TimecodeTests(unittest.TestCase):
    def test_known_values_from_the_delivery_note(self):
        for tc, samples in (("01:00:00:00", 172972800), ("02:00:00:00", 345945600),
                            ("01:01:57:22", 178638460), ("03:14:54:19", 561911350)):
            self.assertEqual(cf.frames_to_samples(cf.parse_tc(tc, RATE), RATE), samples)
        self.assertEqual(cf.seconds_text(719086368), "14980.966")         # from real exports
        self.assertEqual(cf.seconds_text(722579858), "15053.747042")

    def test_impossible_timecodes_are_refused(self):
        for bad in ("01:00:00:24", "01:60:00:00", "1:00:00:00", "", "24:00:00:00"):
            with self.assertRaises(ValueError):
                cf.parse_tc(bad, RATE)


class CopyTests(Case):
    def test_only_the_time_fields_differ(self):
        self.good_cue()
        before = {p.name: p.read_bytes() for p in self.folder.iterdir()}
        rows, out = self.write(ffmpeg=FFMPEG)
        self.assertEqual({r["result"] for r in rows}, {"OK"})
        self.assertEqual(sorted(p.name for p in out.iterdir()), [
            "1m07 Night Drive 01.14.23.10 00_2MIX.wav", "1m07 Night Drive 01.14.23.10 06a_PIANO DRY.wav",
            "1m07 Night Drive 01.14.23.10 Midi.midi", "1m07 Night Drive 01.14.23.10 PRIM Flute.wav"])
        self.assertEqual(before, {p.name: p.read_bytes() for p in self.folder.iterdir()})
        a = before["1m07 Night Drive 01.14.18.20 00_2MIX.wav"]
        b = (out / "1m07 Night Drive 01.14.23.10 00_2MIX.wav").read_bytes()
        self.assertEqual(len(a), len(b))
        layout = lambda d: [(d[p:p + 4], p) for p in (d.index(c) for c in (b"JUNK", b"bext", b"Fake", b"fmt ", b"data", b"iXML"))]
        self.assertEqual(layout(a), layout(b))
        info = bwf_check.parse_wav(b)
        self.assertEqual(info.time_reference, cf.frames_to_samples(NEW, RATE))
        self.assertIn(f"<VALUE>{cf.seconds_text(info.time_reference)}</VALUE>", info.ixml)
        self.assertIn(f"<BWF_TIME_REFERENCE_LOW>{info.time_reference}<", info.ixml)
        self.assertIn("2026-12-17", info.ixml)

    def test_every_length_of_the_seconds_value_keeps_the_file_size(self):
        lengths = set()
        xml = ixml(self.samples)
        for frame in range(OLD, OLD + 3000, 7):
            new = cf.frames_to_samples(frame, RATE)
            out = bytearray(xml)
            for off, was, now, _ in cf.ixml_edits(xml, self.samples, new):
                self.assertEqual(len(was), len(now))
                out[off:off + len(was)] = now
            lengths.add(len(cf.seconds_text(new)))
            info = bwf_check.WavInfo(48000, 2, 24, 1, time_reference=new, ixml=out.decode())
            self.assertEqual(cf.ixml_problems(info, RATE), [])
        self.assertGreater(len(lengths), 1)

    def test_no_room_in_the_ixml_is_refused_not_resized(self):
        short = 719086368                       # 14980.966, a real 4m43 stamp
        tight = ixml(short).replace(b"\t", b"")
        with self.assertRaisesRegex(cf.Refused, "no room"):
            cf.ixml_edits(tight, short, 722579858)

    def test_original_changed_after_approval(self):
        self.good_cue()
        cue = self.scan()
        cf.freeze(cue)
        p = self.folder / "1m07 Night Drive 01.14.18.20 PRIM Flute.wav"
        data = bytearray(p.read_bytes())
        data[5000] ^= 1
        p.write_bytes(data)
        out = self.tmp / "New"
        out.mkdir()
        with self.assertRaisesRegex(cf.Refused, "changed since"):
            cf.write_cue(cue, OLD, NEW, RATE, out, None)
        self.assertEqual(list(out.iterdir()), [])

    def test_added_or_removed_stem_after_approval(self):
        self.good_cue()
        cue = self.scan()
        cf.freeze(cue)
        out = self.tmp / "New"
        out.mkdir()
        extra = self.stem("Late")
        with self.assertRaisesRegex(cf.Refused, "changed since"):
            cf.write_cue(cue, OLD, NEW, RATE, out, None)
        extra.unlink()
        (self.folder / "1m07 Night Drive 01.14.18.20 PRIM Flute.wav").unlink()
        with self.assertRaisesRegex(cf.Refused, "changed since"):
            cf.write_cue(cue, OLD, NEW, RATE, out, None)

    def test_the_checker_catches_a_bad_copy(self):
        src = self.stem("00_2MIX")
        plan = cf.inspect_wav(src, OLD, RATE)
        sha, audio = cf.sha256(src), (plan.audio_offset, plan.audio_size)
        dst = self.tmp / "1m07 Night Drive 01.14.23.10 00_2MIX.wav"
        cf.write_copy(src, dst, self.samples, cf.frames_to_samples(NEW, RATE), sha)
        good = dst.read_bytes()
        self.assertEqual(cf.verify_copy(src, dst, NEW, RATE, sha, audio, FFMPEG), [])

        def broken(offset, value, text):
            data = bytearray(good)
            data[offset:offset + len(value)] = value
            dst.write_bytes(data)
            self.assertIn(text, " | ".join(cf.verify_copy(src, dst, NEW, RATE, sha, audio, None)))
        broken(plan.audio_offset + 999, b"\x01\x02", "outside the time fields")
        at = good.index(b"bext") + 8 + 338
        broken(at, struct.pack("<Q", cf.frames_to_samples(NEW, RATE) + 1), "stamp check")
        broken(good.index(b"2026-12-17"), b"2026-12-23", "outside the time fields")
        broken(good.index(b"<BWF_TIME_REFERENCE_LOW>") + 24, b"9", "BWF_TIME_REFERENCE_LOW")
        broken(good.index(b"70D97"), b"70D98", "other than the start time")
        dst.write_bytes(good)
        wrong = dst.rename(dst.with_name("1m07 Night Drive 01.14.23.11 00_2MIX.wav"))
        self.assertIn("filename", " | ".join(cf.verify_copy(src, wrong, NEW, RATE, sha, audio, None)))

    @unittest.skipUnless(FFMPEG, "ffmpeg not installed")
    def test_ffmpeg_reads_the_stamp_and_the_same_audio(self):
        src = self.stem("00_2MIX")
        ref, md5 = cf.ffmpeg_reads(FFMPEG, src)
        self.assertEqual(ref, str(self.samples))
        self.assertEqual(len(md5), 32)


class HeldTests(Case):
    def test_good_cue_isnt_held(self):
        self.good_cue()
        self.assertEqual(self.scan().problems, [])

    def test_stems(self):
        cases = {
            "no broadcast stamp": dict(bext=False, xml=False),
            "no iXML": dict(xml=False),
            "44100 Hz": dict(sr=44100),
            "16-bit": dict(bits=16),
            "RF64": dict(riff=b"RF64"),
            "drop-frame": dict(xml=ixml(cf.frames_to_samples(OLD, RATE), drop=1)),
            "exported at 25/1": dict(xml=ixml(cf.frames_to_samples(OLD, RATE), speed="25/1")),
            "TIME_REFERENCE_LOW is": dict(xml=ixml(cf.frames_to_samples(OLD + 1, RATE))),
            "also holds the old timecode 01:14:18:20": dict(desc=b"1m07 Night Drive 01.14.18.20"),
            "LIST chunk also holds": dict(extra=chunk(b"LIST", struct.pack("<Q", cf.frames_to_samples(OLD, RATE)))),
        }
        for text, kw in cases.items():
            with self.subTest(text):
                p = self.stem("00_2MIX", **kw)
                self.assertHeld(text)
                p.unlink()

    def test_stamp_disagrees_with_the_name(self):
        self.stem("00_2MIX", data=cubase_bwf(self.samples + 1))
        self.assertHeld("plus part of a frame")
        self.stem("00_2MIX", data=cubase_bwf(self.samples - 2002))
        self.assertHeld("stamp reads 01:14:18:19")

    def test_damaged_files(self):
        good = cubase_bwf(self.samples)
        for data, text in ((good[:-100], "size in the header"), (good + b"junk", "size in the header"),
                           (b"", "not a WAV"), (good[:4] + struct.pack("<I", 0) + good[8:], "size in the header")):
            self.stem("00_2MIX", data=data)
            self.assertHeld(text)

    def test_names(self):
        self.good_cue()
        for name, text in (("1m07 Night Drive 01.14.18.21 Oboe.wav", "the cue starts at"),
                           ("1m07 Night Drive Oboe.wav", "no timecode in the name"),
                           ("1m08 Night Drive 01.14.18.20 Oboe.wav", "doesn't start with 1m07"),
                           ("1m07 Night Drive 01.14.18.20 Oboe (1).wav", "duplicate"),
                           ("1m07 Night Drive 01.14.18.20 Oboe (Mac's conflicted copy).wav", "duplicate"),
                           ("1m07 Night Drive V2 01.14.18.20 Oboe.wav", "more than one version"),
                           ("1m07 Night Drive 01.14.18.20 prim flute.wav", "same stem as"),
                           ("1m07 Night Drive 01.14.18.20 notes.txt", "not a WAV or MIDI")):
            with self.subTest(name):
                p = self.folder / name
                if p.exists():
                    self.skipTest("this disk ignores case, so the two files can't exist side by side")
                p.write_bytes(cubase_bwf(self.samples))
                self.assertHeld(text)
                p.unlink()

    def test_missing_mix_odd_length_and_midi_offset(self):
        self.stem("Piano")
        self.assertHeld("no 00_2MIX")
        self.stem("00_2MIX")
        self.stem("Short", seconds=2)
        self.assertHeld("same length: Short")
        (self.folder / "1m07 Night Drive MIDI.midi").write_bytes(b"MThd\xff\x54\x05\x61\x0e\x12\x14\x00")
        self.assertHeld("start timecode inside")

    def test_output_folder(self):
        for bad in (self.tmp, self.tmp / "Mixdown" / "x", self.tmp / "Dropbox (Personal)" / "x",
                    self.folder / "x"):
            with self.assertRaises(cf.Refused):
                cf.check_output_root(bad, [self.folder])
        cf.check_output_root(self.tmp / "New", [self.folder])


if __name__ == "__main__":
    unittest.main()
