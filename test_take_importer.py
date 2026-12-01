import io
import json
import os
import time
import struct
import tempfile
import unittest
import xml.etree.ElementTree as E
import zipfile
from pathlib import Path

import take_importer as ti

SLIM_1M02 = """<?xml version="1.0" encoding="utf-8"?>
<tracklist2 ds_slim="1">
<obj class="MTempoEvent" ID="1"><float name="BPM" value="120"/><float name="PPQ" value="0"/></obj>
<obj class="MTempoEvent" ID="2"><float name="BPM" value="108"/><float name="PPQ" value="7680"/></obj>
<obj class="MTimeSignatureEvent" ID="3"><int name="Flags" value="8"/><float name="Start" value="0"/><float name="Length" value="1"/><int name="Bar" value="0"/><int name="Numerator" value="4"/><int name="Denominator" value="4"/></obj>
<obj ds_track="Cue" class="MRangeMarkerEvent" ID="4"><float name="Start" value="0"/><float name="Length" value="9600"/><string name="Name" value="1m02 City Pulse 01.01.57.22" wide="true"/></obj>
<obj ds_track="Video Marker" class="MMarkerEvent" ID="5"><float name="Start" value="0"/><string name="Name" value="START 02.00.00.00" wide="true"/></obj>
<ds_tracks><![CDATA[[]]]></ds_tracks>
</tracklist2>
"""


def wav_bytes(seconds=0.1, rate=48000, channels=1, bits=24, bext_tref=None):
    frames = int(seconds * rate)
    data = bytes((i * 7) % 251 for i in range(frames * channels * bits // 8))
    fmt = struct.pack("<HHIIHH", 1, channels, rate, rate * channels * bits // 8, channels * bits // 8, bits)
    chunks = b"fmt " + struct.pack("<I", 16) + fmt
    if bext_tref is not None:
        body = bytearray(602)
        struct.pack_into("<Q", body, 338, bext_tref)
        chunks += b"bext" + struct.pack("<I", 602) + bytes(body)
    chunks += b"data" + struct.pack("<I", len(data)) + data
    return b"RIFF" + struct.pack("<I", 4 + len(chunks)) + b"WAVE" + chunks


def musiversal_zip(path: Path, takes: dict[str, bytes]):
    """Zip inside a zip, with __MACOSX junk, like the 2026-11-16 Flute delivery."""
    inner = io.BytesIO()
    folder = "2026-11-16-271990-Dmitry Selipanov-1m02 City Pulse-Flute stems"
    with zipfile.ZipFile(inner, "w") as z:
        for name, data in takes.items():
            z.writestr(f"{folder}/{name}", data)
            z.writestr(f"__MACOSX/{folder}/._{name}", b"junk")
    with zipfile.ZipFile(path, "w") as z:
        z.writestr(f"{folder}.zip", inner.getvalue())


class PathTests(unittest.TestCase):
    def test_takes_paths_are_invisible_to_the_xml_watcher(self):
        root = Path("/Users/Dmitry/Documents/PROJECTS")
        self.assertTrue(ti.is_takes_path(root / "33 Days/Film Score/1m02 City Pulse/Audio/Takes/Flute - Yuri Villar 2026-11-16/1m02 Flute Yuri Villar takes.xml"))
        self.assertTrue(ti.is_takes_path(root / "_takes_staging/abc/x.xml"))
        self.assertTrue(ti.is_takes_path(Path("/Users/Dmitry/Library/CloudStorage/Dropbox-Personal/Takes Inbox/a.zip")))
        self.assertFalse(ti.is_takes_path(root / "33 Days/Film Score/1m02 City Pulse/1m02 City Pulse V1.1.xml"))
        self.assertFalse(ti.is_takes_path(root / "33 Days/Film Score/1m02 City Pulse/Audio/Flute Take 1.wav"))


class WatcherExclusionTests(unittest.TestCase):
    """Regression (spec §6.4): a generated archive must never reach the XML watcher, which would
    slim it, delete the original and push it to pending_imports."""

    def test_monitor_never_schedules_or_handles_a_takes_archive(self):
        import sys, types
        if "rumps" not in sys.modules:  # menu-bar library: only on the Mac (as in test_cue_saved)
            try:
                import rumps  # noqa: F401
            except ImportError:
                stub = types.ModuleType("rumps")
                stub.App = object
                stub.MenuItem = lambda *a, **k: None
                stub.timer = lambda *a, **k: (lambda f: f)
                stub.alert = stub.quit_application = lambda *a, **k: None
                sys.modules["rumps"] = stub
        try:
            import monitor
        except ImportError as e:  # watchdog missing in this environment
            self.skipTest(str(e))
        p = Path("/Users/Dmitry/Documents/PROJECTS/33 Days/Film Score/1m02 City Pulse/Audio/Takes/Flute - Yuri Villar 2026-11-16/1m02 Flute Yuri Villar takes.xml")
        monitor.schedule_xml(p)
        self.assertNotIn(p, monitor._xml_timers)
        called = []
        orig, monitor._handle_xml = monitor._handle_xml, called.append
        try:
            monitor.handle_xml(p)
        finally:
            monitor._handle_xml = orig
        self.assertEqual(called, [])


class MatchTests(unittest.TestCase):
    D = [
        {"id": "a", "status": "waiting_download", "session_date": "2026-11-16", "player": "Yuri Villar", "instrument": "Flute", "cue_label": "1m02 City Pulse"},
        {"id": "b", "status": "waiting_download", "session_date": "2026-10-27", "player": "Jean-Philippe de Passos", "instrument": "Violin", "cue_label": "1m10"},
        {"id": "c", "status": "placed", "session_date": "2026-11-16", "player": "Yuri Villar", "instrument": "Flute", "cue_label": "1m02 City Pulse"},
    ]

    def test_real_zip_name(self):
        self.assertEqual(ti.parse_zip_name("2026-11-16-271990-1m02 City Pulse-Yuri Villar-Flute.zip"),
                         {"date": "2026-11-16", "session_no": "271990", "rest": "1m02 City Pulse-Yuri Villar-Flute"})
        found = ti.match_deliveries("2026-11-16-271990-1m02 City Pulse-Yuri Villar-Flute.zip", self.D)
        self.assertEqual([d["id"] for d in found], ["a"])  # the placed one is not waiting

    def test_hyphens_in_the_player_name(self):
        found = ti.match_deliveries("2026-10-27-260001-1m10-Jean-Philippe de Passos-Violin.zip", self.D)
        self.assertEqual([d["id"] for d in found], ["b"])

    def test_wrong_date_or_other_names_match_nothing(self):
        self.assertEqual(ti.match_deliveries("2026-11-17-271990-1m02 City Pulse-Yuri Villar-Flute.zip", self.D), [])
        self.assertEqual(ti.match_deliveries("takes.zip", self.D), [])


class ExtractTests(unittest.TestCase):
    def test_nested_zip_audio_only_flat_and_safe(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            musiversal_zip(tmp / "d.zip", {"Flute Take 1.wav": wav_bytes(), "Flute Take 1_1.wav": wav_bytes(), "notes.txt": b"x"})
            with zipfile.ZipFile(tmp / "d.zip", "a") as z:
                z.writestr("../../evil.wav", wav_bytes())  # can't escape the destination
            out = ti.extract_audio(tmp / "d.zip", tmp / "x")
            self.assertEqual(sorted(p.name for p in out), ["Flute Take 1.wav", "Flute Take 1_1.wav", "evil.wav"])
            self.assertTrue(all(p.parent == tmp / "x" for p in out))
            self.assertFalse((tmp.parent / "evil.wav").exists())

    def test_take_sets_from_the_real_delivery(self):
        names = [f"Flute Take {n}.wav" for n in range(1, 18)] + [f"Flute Take {n}_1.wav" for n in range(1, 13)] \
            + ["Flute Comp A.wav", "Flute Comp A_1.wav"]
        sets = ti.group_takes([Path(n) for n in names])
        self.assertEqual([s["alt"] for s in sets], ["", "_1"])
        self.assertEqual([p.name for p in sets[0]["comps"]], ["Flute Comp A.wav"])
        self.assertEqual(len(sets[0]["takes"]), 17)
        self.assertEqual(sets[0]["takes"][1], (2, Path("Flute Take 2.wav")))  # natural order, not 10 after 1
        self.assertEqual(sets[0]["takes"][-1], (17, Path("Flute Take 17.wav")))
        self.assertTrue(sets[0]["numbered"])
        self.assertEqual(len(sets[1]["takes"]), 12)
        self.assertEqual([p.name for p in sets[1]["comps"]], ["Flute Comp A_1.wav"])

    def test_take_numbers_are_the_players_own(self):
        # gaps stay gaps: Take 5 is T05, the last take recorded stays the last
        sets = ti.group_takes([Path(n) for n in ["Cello Take 1.wav", "Cello Take 2.wav", "Cello Take 5.wav", "Cello COMP final.wav"]])
        self.assertEqual(len(sets), 1)
        self.assertEqual([n for n, _ in sets[0]["takes"]], [1, 2, 5])
        self.assertEqual([p.name for p in sets[0]["comps"]], ["Cello COMP final.wav"])

    def test_underscore_numbers_alone_are_takes_not_a_second_track(self):
        sets = ti.group_takes([Path(n) for n in ["Flute_1.wav", "Flute_2.wav", "Flute_3.wav"]])
        self.assertEqual([s["alt"] for s in sets], [""])
        self.assertEqual([n for n, _ in sets[0]["takes"]], [1, 2, 3])

    def test_names_without_numbers_fall_back_to_file_order_and_say_so(self):
        sets = ti.group_takes([Path(n) for n in ["take b.wav", "take a.wav"]])
        self.assertFalse(sets[0]["numbered"])
        self.assertEqual([(n, p.name) for n, p in sets[0]["takes"]], [(1, "take a.wav"), (2, "take b.wav")])


class WavTests(unittest.TestCase):
    def test_stamp_adds_bext_and_keeps_the_audio(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "a.wav", Path(tmp) / "b.wav"
            src.write_bytes(wav_bytes())
            self.assertIsNone(ti.wav_info(src)["time_reference"])
            ti.stamp_time_reference(src, dst, 178_638_460)
            a, b = ti.wav_info(src), ti.wav_info(dst)
            self.assertEqual(b["time_reference"], 178_638_460)
            self.assertEqual(a["frames"], b["frames"])
            sa, sb = src.read_bytes(), dst.read_bytes()
            self.assertEqual(sa[a["data_offset"]:], sb[b["data_offset"]:])

    def test_stamp_updates_an_existing_bext(self):
        with tempfile.TemporaryDirectory() as tmp:
            src, dst = Path(tmp) / "a.wav", Path(tmp) / "b.wav"
            src.write_bytes(wav_bytes(bext_tref=0))
            ti.stamp_time_reference(src, dst, 1234)
            self.assertEqual(ti.wav_info(dst)["time_reference"], 1234)
            self.assertEqual(len(src.read_bytes()), len(dst.read_bytes()))


class Bar1Tests(unittest.TestCase):
    def test_bar1_values(self):
        self.assertEqual(ti.bar1_from_slim(SLIM_1M02), "01.01.57.22")
        self.assertEqual(ti.bar1_samples("01.01.57.22", "23.976", 48000), 178_638_460)
        self.assertAlmostEqual(ti.bar1_seconds("01.01.57.22", "23.976"), 3721.6345833, places=6)

    def test_bar1_from_a_plain_cubase_export(self):
        plain = """<?xml version="1.0" encoding="utf-8"?><tracklist2>
<obj class="MRangeMarkerEvent" ID="9"><float name="Start" value="0"/><string name="Name" value="START 02.00.00.00"/></obj>
<obj class="MRangeMarkerEvent" ID="10"><float name="Start" value="0"/><float name="Length" value="9600"/><string name="Name" value="1m02 City Pulse 01.01.57.22"/></obj>
</tracklist2>"""
        self.assertEqual(ti.bar1_from_slim(plain, "1m02"), "01.01.57.22")
        self.assertIsNone(ti.bar1_from_slim(plain, "2m17"))

    def test_bar1_falls_back_to_the_review_mixdown(self):
        with tempfile.TemporaryDirectory() as tmp:
            cue = Path(tmp)
            (cue / "Mixdown").mkdir()
            (cue / "Mixdown" / "1m02 City Pulse - NO SAX.wav").write_bytes(wav_bytes())
            (cue / "Mixdown" / "1m02 City Pulse V1.1 01.01.57.22.wav").write_bytes(wav_bytes())
            self.assertEqual(ti.find_bar1(cue, "1m02"), ("01.01.57.22", "1m02 City Pulse V1.1 01.01.57.22.wav"))

    def test_guides_with_newer_dates_still_count(self):
        with tempfile.TemporaryDirectory() as tmp:
            cue = Path(tmp)
            (cue / "Scores").mkdir()
            (cue / "Scores" / "1m02 City Pulse - FLUTE GUIDE.wav").write_bytes(wav_bytes(1.0, channels=2))
            # copied today, after the session: none predates it, so all guides count
            self.assertEqual([round(x, 3) for x in ti.guide_lengths(cue, "2026-11-16")], [1.0])

    def test_position_rules(self):
        take = {"seconds": 118.243771, "time_reference": None}
        self.assertEqual(ti.position_rule(take, [118.701688], None), "length")  # Musiversal: 0.46 s shorter
        self.assertEqual(ti.position_rule(take, [103.303292], None), "unknown")
        self.assertEqual(ti.position_rule({"seconds": 5, "time_reference": 0}, [], 99), "bwf")
        self.assertEqual(ti.position_rule({"seconds": 5, "time_reference": 99}, [], 99), "bwf")
        self.assertEqual(ti.position_rule({"seconds": 5, "time_reference": 12345}, [], 99), "unknown")


class BusTests(unittest.TestCase):
    def test_template_family_buses(self):
        bus = lambda key, delivered=None: ti.bus_for({"instrument_key": key, "instrument": delivered or key}, {})
        self.assertEqual(bus("Flute"), "01a_WW MELODY DRY")
        self.assertEqual(bus("Saxophone", "Saxophone (Alto)"), "01a_WW MELODY DRY")
        self.assertEqual(bus("English Horn"), "01a_WW MELODY DRY")      # not brass
        self.assertEqual(bus(None, "Euphonium"), "02a_BRS MELODY DRY")
        self.assertEqual(bus("Violin Solo", "Violin"), "07g_STR CHAMBER MELODY DRY")
        self.assertEqual(bus("Cello Solo"), "07g_STR CHAMBER MELODY DRY")
        self.assertEqual(bus("Bass Guitar"), "13b_BASS GTR DRY")         # not a double bass
        self.assertEqual(bus(None, "Vocals (English)"), "13f_VOX LEAD DRY")
        self.assertEqual(bus("Harp"), "05a_HARP DRY")
        self.assertIsNone(bus("Taikos"))
        self.assertEqual(ti.bus_for({"instrument_key": "Oboe"}, {"oboe": "01b_WW HIGH LONGS DRY"}), "01b_WW HIGH LONGS DRY")


class ArchiveTests(unittest.TestCase):
    def test_two_tracks_lanes_bus_and_project_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            infos = []
            for n in range(3):
                p = Path(tmp) / f"T{n}.wav"
                p.write_bytes(wav_bytes(0.1 + n * 0.01))
                infos.append((p, ti.wav_info(p)))
            root = E.fromstring(SLIM_1M02)
            tempo = [o for o in root.iter("obj") if o.get("class") == "MTempoEvent"]
            sig = [o for o in root.iter("obj") if o.get("class") == "MTimeSignatureEvent"]
            xml = ti.build_archive([
                {"name": "Flute – Yuri Villar", "bus": "01a_WW MELODY DRY",
                 "events": [{"path": p, "name": p.stem, "info": i} for p, i in infos[:2]]},
                {"name": "Flute (2) – Yuri Villar", "bus": None,
                 "events": [{"path": infos[2][0], "name": "T2 (position unknown)", "info": infos[2][1]}]},
            ], ti.bar1_seconds("01.01.57.22", "23.976"), tempo, sig)
            r = E.fromstring(xml)
            tracks = [o for o in r.iter("obj") if o.get("class") == "MAudioTrackEvent"]
            self.assertEqual(len(tracks), 2)
            names = [next(c for c in t.find("obj[@name='Node']") if c.get("name") == "Name").get("value") for t in tracks]
            self.assertEqual(names, ["Flute – Yuri Villar", "Flute (2) – Yuri Villar"])
            ev = [o for o in tracks[0].iter("obj") if o.get("class") == "MAudioEvent"]
            vals = [{c.get("name"): c.get("value") for c in e} for e in ev]
            self.assertEqual([v.get("Lane") for v in vals], [None, "1"])  # first lane has no Lane
            self.assertEqual([v["Priority"] for v in vals], ["2", "1"])  # default: the first lane plays
            self.assertEqual({v["Start"] for v in vals}, {"0"})
            self.assertEqual([v["Description"] for v in vals], ["T0", "T1"])
            paths = [o for o in tracks[0].iter("obj") if o.get("class") == "FNPath"]
            self.assertEqual([next(c for c in p if c.get("name") == "Name").get("value") for p in paths], ["T0.wav", "T1.wav"])
            # every object ID is defined once, and every reference points at a definition
            defs = [e.get("ID") for e in r.iter() if e.get("ID") and e.get("class")]
            self.assertEqual(len(defs), len(set(defs)))
            refs = {e.get("ID") for e in r.iter() if e.get("ID") and not e.get("class")}
            self.assertLessEqual(refs, set(defs))
            # tempo map from the cue, and its project start
            bpms = [c.get("value") for o in tracks[0].iter("obj") if o.get("class") == "MTempoEvent" for c in o if c.get("name") == "BPM"]
            self.assertEqual(bpms, ["120", "108"])
            setup = r.find("obj[@class='PArrangeSetup']")
            self.assertAlmostEqual(float(setup.find("member[@name='Start']/float").get("value")), 3721.6345833, places=6)
            # bus: track 1 routed by name; track 2 has no output setting (Cubase default)
            buses = {next(c for c in i if c.get("name") == "Name").get("value"): next(c for c in i if c.get("name") == "Bus UID").get("value")
                     for i in r.find("obj[@class='ExternalRouting']/member[@name='Audio']/list[@name='Bus']")}
            self.assertIn("01a_WW MELODY DRY", buses)
            out1 = next(m for m in tracks[0].iter("member") if m.get("name") == "OutputBusValue")
            self.assertEqual(out1.find("int").get("value"), buses["01a_WW MELODY DRY"])
            self.assertFalse(any(m.get("name") == "OutputBusValue" for m in tracks[1].iter("member")))


class PlaceTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name) / "PROJECTS"
        self.cue = self.root / "33 Days" / "Film Score" / "1m02 City Pulse"
        (self.cue / "Scores").mkdir(parents=True)
        (self.cue / "Scores" / "1m02 City Pulse - FLUTE GUIDE.wav").write_bytes(wav_bytes(1.0, channels=2))
        (self.cue / "1m02 City Pulse V1.1.xml").write_text(SLIM_1M02)
        (self.root / "33 Days" / "Film Score" / "1m04 City Pulse Pt II").mkdir()
        self.delivery = {"id": "d0000001-0000-4000-8000-000000000000", "source": "musiversal", "instrument": "Flute",
                         "instrument_key": "Flute", "player": "Yuri Villar", "session_date": "2099-01-01",
                         "project_title": "33 Days", "cubase_folder_name": None, "frame_rate": None,
                         "cue_number": "1m02", "cue_title": "City Pulse", "theme_name": None}

    def tearDown(self):
        self.tmp.cleanup()

    def test_files_stamps_and_lays_out_a_musiversal_delivery(self):
        z = Path(self.tmp.name) / "2026-11-16-271990-1m02 City Pulse-Yuri Villar-Flute.zip"
        takes = {"Flute Take 1.wav": wav_bytes(0.6), "Flute Take 2.wav": wav_bytes(0.6),
                 "Flute Take 1_1.wav": wav_bytes(0.6), "Flute Comp A.wav": wav_bytes(0.6)}
        musiversal_zip(z, takes)
        r = ti.place_delivery(z, self.delivery, self.root, cfg={})
        dest = self.root / r["dest_path"]
        self.assertEqual(dest, self.cue / "Audio" / "Takes" / "Flute - Yuri Villar 2099-01-01")
        self.assertEqual(sorted(p.name for p in (dest / "_original").iterdir()), sorted(takes))
        for name, data in takes.items():  # originals byte-identical
            self.assertEqual((dest / "_original" / name).read_bytes(), data)
        work = sorted(p.name for p in dest.glob("*.wav"))
        # two take sets: "Flute 1" and "Flute 2", no brackets
        self.assertEqual(work, ["1m02 Flute 1 Yuri Villar Comp A.wav", "1m02 Flute 1 Yuri Villar T01.wav",
                                "1m02 Flute 1 Yuri Villar T02.wav", "1m02 Flute 2 Yuri Villar T01.wav"])
        self.assertEqual(ti.wav_info(dest / "1m02 Flute 1 Yuri Villar T01.wav")["time_reference"], 178_638_460)
        self.assertEqual(r["summary"], "2 takes + 1 on a second track · all at bar 1")
        self.assertEqual(set(r["position_summary"].values()), {"length"})  # 0.4 s shorter than the guide
        self.assertEqual(r["warnings"], [])
        archive = self.root / r["archive_path"]
        self.assertTrue(ti.is_takes_path(archive))
        tracks = [o for o in E.fromstring(archive.read_bytes()).iter("obj") if o.get("class") == "MAudioTrackEvent"]
        self.assertEqual(len(tracks), 2)
        first = [next(c for c in e if c.get("name") == "Description").get("value")
                 for e in tracks[0].iter("obj") if e.get("class") == "MAudioEvent"]
        self.assertEqual(first, ["1m02 Flute 1 Yuri Villar Comp A", "1m02 Flute 1 Yuri Villar T01", "1m02 Flute 1 Yuri Villar T02"])
        names = [next(c for c in t.find("obj[@name='Node']") if c.get("name") == "Name").get("value") for t in tracks]
        self.assertEqual(names, ["Flute 1 – Yuri Villar", "Flute 2 – Yuri Villar"])
        meta = json.loads((dest / "delivery.json").read_text())
        self.assertEqual(meta["bar1_timecode"], "01.01.57.22")
        self.assertFalse((self.root / ti.STAGING_NAME / self.delivery["id"]).exists())
        # a second delivery for the same day never touches the first folder
        r2 = ti.place_delivery(z, self.delivery, self.root, cfg={})
        self.assertTrue(r2["dest_path"].endswith("2099-01-01 (2)"))

    def test_without_a_comp_the_latest_take_plays_and_numbers_are_kept(self):
        z = Path(self.tmp.name) / "x.zip"
        musiversal_zip(z, {"Cello Take 2.wav": wav_bytes(0.6), "Cello Take 5.wav": wav_bytes(0.6), "Cello Take 12.wav": wav_bytes(0.6)})
        r = ti.place_delivery(z, {**self.delivery, "instrument": "Cello", "instrument_key": "Cello Solo"}, self.root, cfg={})
        dest = self.root / r["dest_path"]
        self.assertEqual(sorted(p.name for p in dest.glob("*.wav")),
                         ["1m02 Cello Solo Yuri Villar T02.wav", "1m02 Cello Solo Yuri Villar T05.wav", "1m02 Cello Solo Yuri Villar T12.wav"])
        ev = [o for o in E.fromstring((self.root / r["archive_path"]).read_bytes()).iter("obj") if o.get("class") == "MAudioEvent"]
        vals = [{c.get("name"): c.get("value") for c in e} for e in ev]
        self.assertEqual([v["Description"][-3:] for v in vals], ["T02", "T05", "T12"])
        top = max(vals, key=lambda v: int(v["Priority"]))
        self.assertEqual(top["Description"][-3:], "T12")  # the latest take plays

    def test_with_a_comp_the_comp_plays(self):
        z = Path(self.tmp.name) / "x.zip"
        musiversal_zip(z, {"Flute Take 1.wav": wav_bytes(0.6), "Flute Take 2.wav": wav_bytes(0.6), "flute_COMP.wav": wav_bytes(0.6)})
        r = ti.place_delivery(z, self.delivery, self.root, cfg={})
        ev = [o for o in E.fromstring((self.root / r["archive_path"]).read_bytes()).iter("obj") if o.get("class") == "MAudioEvent"]
        vals = [{c.get("name"): c.get("value") for c in e} for e in ev]
        self.assertEqual(max(vals, key=lambda v: int(v["Priority"]))["Description"], "1m02 Flute Yuri Villar Comp A")

    def test_takes_that_match_no_guide_are_flagged(self):
        z = Path(self.tmp.name) / "x.zip"
        musiversal_zip(z, {"Flute Take 1.wav": wav_bytes(3.5)})
        r = ti.place_delivery(z, self.delivery, self.root, cfg={})
        self.assertEqual(r["summary"], "1 takes · 1 position unknown")
        self.assertTrue(any("don't match a guide" in w for w in r["warnings"]))

    def test_no_cue_folder_is_a_clear_failure(self):
        z = Path(self.tmp.name) / "x.zip"
        musiversal_zip(z, {"Flute Take 1.wav": wav_bytes()})
        with self.assertRaisesRegex(LookupError, "no unique cue project folder for 2m17"):
            ti.place_delivery(z, {**self.delivery, "cue_number": "2m17", "cue_title": "Welcome"}, self.root, cfg={})


class FakeWorker:
    secret = "s"

    def __init__(self, deliveries):
        self.deliveries, self.claims, self.updates = deliveries, [], []

    def waiting(self): return self.deliveries
    def claim(self, id_, session_no=None):
        self.claims.append((id_, session_no))
        return {"claimed": True, "delivery": {"id": id_, "session_no": session_no}}
    def update(self, **f): self.updates.append(f); return {"ok": True}


class InboxTests(unittest.TestCase):
    def test_settled_zip_is_claimed_placed_and_moved_to_done(self):
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            pt = PlaceTests(); pt.setUp()
            try:
                inbox = tmp / "Takes Inbox"; inbox.mkdir()
                z = inbox / "2099-01-01-271990-1m02 City Pulse-Yuri Villar-Flute.zip"
                musiversal_zip(z, {"Flute Take 1.wav": wav_bytes(0.6)})
                d = {**pt.delivery, "status": "waiting_download", "cue_label": "1m02 City Pulse"}
                w, now = FakeWorker([d]), [z.stat().st_mtime + 100]
                imp = ti.TakeImporter(lambda m: None, worker=w, inbox=inbox, watch_root=pt.root, now=lambda: now[0], downloads=False)
                imp.tick()                       # first sight: not settled yet
                self.assertEqual(w.claims, [])
                imp.tick()                       # unchanged and old enough
                self.assertEqual(w.claims, [(d["id"], "271990")])
                self.assertEqual(w.updates[0]["status"], "placed")
                self.assertTrue((inbox / "_done" / z.name).exists())
                self.assertFalse(z.exists())
            finally:
                pt.tearDown()

    def test_unmatched_zip_waits_then_tells_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            inbox = Path(tmp)
            z = inbox / "random.zip"
            z.write_bytes(b"PK")
            sent, now = [], [z.stat().st_mtime + 100]
            imp = ti.TakeImporter(lambda m: None, send_telegram=sent.append, worker=FakeWorker([]), inbox=inbox, now=lambda: now[0], downloads=False)
            imp.tick(); imp.tick()
            self.assertEqual(sent, [])
            now[0] += ti.NO_MATCH_GIVE_UP + 1
            imp.tick(); imp.tick()
            self.assertEqual(len(sent), 1)
            self.assertIn("no waiting delivery fits", sent[0])
            self.assertTrue(z.exists())  # left where it is


class RecDeliveryTests(unittest.TestCase):
    """Takes from anywhere: Telegram /rec makes a waiting delivery; any zip or folder dropped then is it."""

    def setUp(self):
        self.pt = PlaceTests(); self.pt.setUp()
        self.inbox = Path(self.pt.tmp.name) / "Takes Inbox"; self.inbox.mkdir()
        self.d = {**self.pt.delivery, "id": "d0000002-0000-4000-8000-000000000000", "source": "telegram",
                  "status": "waiting_download", "instrument": "Cello", "instrument_key": "Cello Solo",
                  "player": "Anna Petrova", "session_date": "2099-01-02"}

    def tearDown(self):
        self.pt.tearDown()

    def run_inbox(self, deliveries):
        w = FakeWorker(deliveries)
        now = [time.time() + 100]
        imp = ti.TakeImporter(lambda m: None, worker=w, inbox=self.inbox, watch_root=self.pt.root, now=lambda: now[0], downloads=False)
        imp.tick(); imp.tick()
        return w

    def test_a_folder_with_any_name_goes_to_the_waiting_rec(self):
        folder = self.inbox / "from anna"
        (folder / "sub").mkdir(parents=True)
        (folder / "Take_1.wav").write_bytes(wav_bytes(0.6))
        (folder / "sub" / "Take_2.wav").write_bytes(wav_bytes(0.6))
        (folder / ".DS_Store").write_bytes(b"x")
        old = time.time() - 100
        for f in folder.rglob("*"):
            os.utime(f, (old, old))
        w = self.run_inbox([self.d])
        self.assertEqual(w.updates[0]["status"], "placed", w.updates)
        dest = self.pt.root / w.updates[0]["dest_path"]
        self.assertEqual(dest.name, "Cello Solo - Anna Petrova 2099-01-02")
        self.assertEqual(sorted(p.name for p in dest.glob("*.wav")),
                         ["1m02 Cello Solo Anna Petrova T01.wav", "1m02 Cello Solo Anna Petrova T02.wav"])
        self.assertTrue((self.inbox / "_done" / "from anna").is_dir())

    def test_a_musiversal_zip_never_goes_to_a_rec(self):
        self.assertEqual(ti.match_manual("2026-11-16-271990-1m02 City Pulse-Yuri Villar-Flute.zip", [self.d]), [])

    def test_several_waiting_recs_pick_by_cue_number_in_the_name(self):
        other = {**self.d, "id": "x", "cue_number": "2m17"}
        self.assertEqual([d["id"] for d in ti.match_manual("2m17 sax.zip", [self.d, other])], ["x"])
        self.assertEqual(len(ti.match_manual("takes.zip", [self.d, other])), 2)  # still unclear: told on Telegram


class DownloadsTests(unittest.TestCase):
    """Musiversal zips straight from ~/Downloads: only matching ones, silently otherwise."""

    def setUp(self):
        self.pt = PlaceTests(); self.pt.setUp()
        base = Path(self.pt.tmp.name)
        self.inbox = base / "Takes Inbox"; self.inbox.mkdir()
        self.dl = base / "Downloads"; self.dl.mkdir()
        self.d = {**self.pt.delivery, "status": "waiting_download", "cue_label": "1m02 City Pulse", "session_date": "2099-01-01"}
        self.name = "2099-01-01-271990-1m02 City Pulse-Yuri Villar-Flute"

    def tearDown(self):
        self.pt.tearDown()

    def run_ticks(self, deliveries, sent=None):
        w = FakeWorker(deliveries)
        now = [time.time() + 100]
        imp = ti.TakeImporter(lambda m: None, send_telegram=(sent.append if sent is not None else None), worker=w,
                              inbox=self.inbox, watch_root=self.pt.root, now=lambda: now[0], downloads=str(self.dl))
        imp.tick(); imp.tick()
        return w

    def age(self, path):
        old = time.time() - 100
        for f in [path, *path.rglob("*")] if path.is_dir() else [path]:
            os.utime(f, (old, old))

    def test_a_downloaded_musiversal_zip_is_filed_and_moved_to_done(self):
        z = self.dl / f"{self.name}.zip"
        musiversal_zip(z, {"Flute Take 1.wav": wav_bytes(0.6)})
        self.age(z)
        w = self.run_ticks([self.d])
        self.assertEqual(w.claims, [(self.d["id"], "271990")])
        self.assertEqual(w.updates[0]["status"], "placed")
        self.assertFalse(z.exists())
        self.assertTrue((self.inbox / "_done" / z.name).exists())  # the backup copy in Dropbox

    def test_safari_unzipped_folder_counts_too(self):
        folder = self.dl / self.name
        folder.mkdir()
        musiversal_zip(folder / "inner.zip", {"Flute Take 1.wav": wav_bytes(0.6), "Flute Take 2.wav": wav_bytes(0.6)})
        self.age(folder)
        w = self.run_ticks([self.d])
        self.assertEqual(w.updates[0]["status"], "placed")
        self.assertEqual(w.updates[0]["take_count"], 2)
        self.assertTrue((self.inbox / "_done" / self.name).is_dir())

    def test_other_downloads_are_never_touched_or_reported(self):
        other = self.dl / "invoice.zip"; other.write_bytes(b"PK")
        stale = self.dl / "2099-01-05-1-Song-Someone-Oboe.zip"; stale.write_bytes(b"PK")  # no waiting delivery
        self.age(other); self.age(stale)
        sent = []
        w = self.run_ticks([self.d], sent)
        self.assertEqual(w.claims, [])
        self.assertTrue(other.exists() and stale.exists())
        self.assertEqual(sent, [])

    def test_no_permission_for_downloads_tells_once(self):
        sent = []
        imp = ti.TakeImporter(lambda m: None, send_telegram=sent.append, worker=FakeWorker([]), inbox=self.inbox,
                              watch_root=self.pt.root, downloads=str(self.dl))
        orig = Path.iterdir
        def deny(self_):
            if self_ == imp.downloads:
                raise PermissionError("Operation not permitted")
            return orig(self_)
        Path.iterdir = deny
        try:
            imp.tick(); imp.tick()
        finally:
            Path.iterdir = orig
        self.assertEqual(len(sent), 1)
        self.assertIn("Files and Folders", sent[0])


if __name__ == "__main__":
    unittest.main()
