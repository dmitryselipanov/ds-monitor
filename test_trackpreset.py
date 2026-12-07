import json
import os
import tempfile
import time
import unittest
from pathlib import Path

import preset_sync as ps
import preset_watch as pw
import trackpreset as tp


def preset(name="Synth Arp", instrument="Kontakt 8", meta=None, inserts=(), body="", nl="\r") -> bytes:
    """A small track preset in the shape Cubase 15 writes (2026-12-04 samples): CR lines, the
    metadata root, the instrument in the Synth Slot, inserts, the tag block last."""
    meta = meta if meta is not None else {"MediaType": "TrackPreset|Instrument"}
    tags = []
    for k in sorted(meta):
        v = meta[k]
        if isinstance(v, int):
            tags.append(f'         <int name="{k}" value="{v}"/>')
        else:
            tags.append(f'         <string name="{k}" value="{v}"/>')
    ins = []
    for n in inserts:
        ins += ['                           <string name="Plugin isA" value="VstCtrlInternalEffect"/>',
                '                           <member name="Plugin">',
                f'                              <string name="Plugin Name" value="{n}" wide="true"/>',
                '                           </member>']
    lines = [
        '<?xml version="1.0" encoding="utf-8"?>', '<trackpreset>', '   <rootObjects>',
        '      <root name="trackattributes" ID="111"/>', '      <root name="metadata" ID="222"/>',
        '   </rootObjects>', '',
        '   <obj class="Attributes" ID="111">', '      <list name="trackdata" type="list">', '         <item>',
        '            <string name="metaclassid" value="MInstrumentTrackEvent"/>',
        '            <string name="tracktype" value="Instrument"/>',
        '            <obj class="MListNode" name="Node" ID="333">',
        f'               <string name="Name" value="{name}" wide="true"/>',
        '            </obj>',
        '                  <member name="Synth Slot">',
        '                     <member name="Plugin">',
        f'                        <string name="Plugin Name" value="{name}" wide="true"/>',
        f'                        <string name="Original Plugin Name" value="{instrument}" wide="true"/>',
        '                        <bin name="audioComponent">ABCDEF' + body + '</bin>',
        '                     </member>', '                  </member>',
        '                        <string name="Plugin Name" value="Standard Panner" wide="true"/>',
        *ins,
        '         </item>', '      </list>', '   </obj>', '',
        '   <obj class="Attributes" ID="222">', '      <member name="Additional Attributes">',
        *tags, '      </member>', '   </obj>', '', '</trackpreset>', '']
    return nl.join(lines).encode("utf-8")


class FileFormat(unittest.TestCase):
    def test_reads_tags_and_instrument(self):
        d = preset(meta={"MediaAuthor": "Dmitry Selipanov", "MediaRating": 4,
                         "MediaType": "TrackPreset|Instrument", "MusicalCategory": "Drum&amp;Perc"},
                   inserts=["Pro-Q 4", "soothe2"])
        i = tp.info(d)
        self.assertEqual(i["type"], "Instrument")
        self.assertEqual(i["name"], "Synth Arp")
        self.assertEqual(i["instrument"], "Kontakt 8")
        self.assertEqual(i["effects"], ["Pro-Q 4", "soothe2"])
        self.assertEqual(i["meta"]["MediaRating"], 4)
        self.assertEqual(i["meta"]["MusicalCategory"], "Drum&Perc")

    def test_unchanged_tags_rewrite_byte_for_byte(self):
        for nl in ("\r", "\n", "\r\n"):
            d = preset(meta={"MediaAuthor": "Dmitry Selipanov", "MediaRating": 4,
                             "MediaType": "TrackPreset|Instrument"}, nl=nl)
            d = d.replace(b'"MediaType" value="TrackPreset|Instrument"/>',
                          b'"MediaType" value="TrackPreset|Instrument" wide="true"/>')
            self.assertEqual(tp.write_meta(d, tp.read_meta(d)), d)

    def test_writes_tags_only_in_the_tag_block(self):
        d = preset()
        new = tp.write_meta(d, {"MediaComment": 'Dark & "low" <pad>', "MediaProjectName": "Лёд",
                                "MediaRating": 5, "MusicalCategory": "Synth Pad", "MediaType": "Other"})
        self.assertEqual(tp.body_hash(new), tp.body_hash(d))
        self.assertEqual(new.split(b'<obj class="Attributes" ID="222">')[0],
                         d.split(b'<obj class="Attributes" ID="222">')[0])
        m = tp.read_meta(new)
        self.assertEqual(m["MediaComment"], 'Dark & "low" <pad>')
        self.assertEqual(m["MediaProjectName"], "Лёд")
        self.assertEqual(m["MediaType"], "TrackPreset|Instrument")   # Cubase's own: kept
        self.assertNotIn(b"\n", new)                                   # CR file stays CR
        self.assertIn(b'<int name="MediaRating" value="5"/>', new)
        self.assertIn(b'"MediaProjectName" value="\xd0\x9b\xd1\x91\xd0\xb4" wide="true"/>', new)
        names = [l.split(b'name="')[1].split(b'"')[0] for l in new.split(b"\r") if b"value=" in l][-5:]
        self.assertEqual(names, sorted(names))                         # A–Z like Cubase

    def test_empty_value_removes_a_tag(self):
        d = preset(meta={"MediaComment": "x", "MediaType": "TrackPreset|Instrument"})
        self.assertNotIn("MediaComment", tp.read_meta(tp.write_meta(d, {"MediaComment": ""})))

    def test_body_hash_changes_when_track_changes(self):
        self.assertNotEqual(tp.body_hash(preset(body="1")), tp.body_hash(preset(body="2")))
        self.assertEqual(tp.body_hash(preset()),
                         tp.body_hash(tp.write_meta(preset(), {"MediaComment": "y"})))

    def test_restore_lost(self):
        old = {"MediaComment": "pad", "MediaRating": 4, "MediaType": "TrackPreset|Instrument"}
        self.assertEqual(tp.restore_lost(old, {"MediaType": "TrackPreset|Instrument", "MediaRating": 2}),
                         {"MediaType": "TrackPreset|Instrument", "MediaRating": 2, "MediaComment": "pad"})
        self.assertIsNone(tp.restore_lost(old, dict(old)))


class Library(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        for d in ("Instrument/DEVELOPERS/OT", "Instrument/DEVELOPERS/SF", "Instrument/PROJECTS/HG",
                  "Instrument/PROJECTS/33 Days", "Audio/Bratstvo", "Multi/KOLA"):
            (self.root / d).mkdir(parents=True)

    def tearDown(self):
        self.tmp.cleanup()

    def test_place(self):
        r = self.root
        self.assertEqual(tp.place(r / "Instrument/x.trackpreset", r)["kind"], "loose")
        self.assertEqual(tp.place(r / "Instrument/PROJECTS/HG/x.trackpreset", r),
                         {"type": "Instrument", "kind": "project", "folder": "HG"})
        self.assertEqual(tp.place(r / "Instrument/DEVELOPERS/SF/x.trackpreset", r)["kind"], "developer")
        self.assertEqual(tp.place(r / "Audio/Bratstvo/x.trackpreset", r),
                         {"type": "Audio", "kind": "project", "folder": "Bratstvo"})

    def test_folders(self):
        self.assertEqual(tp.project_folders(self.root), ["33 Days", "HG"])
        self.assertEqual(tp.project_folders(self.root, "Multi"), ["KOLA"])
        self.assertEqual(tp.developer_folders(self.root), ["OT", "SF"])
        self.assertEqual(tp.folder_for(self.root, "Audio", "project", "New"), self.root / "Audio/New")
        self.assertEqual(tp.folder_for(self.root, "Instrument", "project", "New"),
                         self.root / "Instrument/PROJECTS/New")

    def test_project_names(self):
        index = {"a": {"kind": "project", "folder": "HG", "meta": {"MediaProjectName": "Holiguards"}}}
        self.assertEqual(tp.project_name("HG", index, {}), "Holiguards")
        self.assertEqual(tp.project_name("KOLA", {}, {}), "Superdeep")
        self.assertEqual(tp.project_name("Keys", {}, {}), "Keys")
        self.assertEqual(tp.project_name("Keys", {}, {"preset_projects": {"keys": "Major"}}), "Major")
        self.assertEqual(tp.match_project_folder("Holiguards", ["33 Days", "HG"], index, {}), "HG")
        self.assertEqual(tp.match_project_folder("33 days", ["33 Days", "HG"], index, {}), "33 Days")
        self.assertIsNone(tp.match_project_folder("Major", ["33 Days", "HG"], index, {}))

    def test_guess_developer(self):
        index = {str(i): {"kind": "developer", "folder": "OT", "instrument": "SINE Player"} for i in range(5)}
        index.update({f"k{i}": {"kind": "developer", "folder": f, "instrument": "Kontakt 7"}
                      for i, f in enumerate(["OT", "SF", "SF"])})
        self.assertEqual(tp.guess_developer("SINE Player", ["OT", "SF"], index), "OT")
        self.assertIsNone(tp.guess_developer("Kontakt 7", ["OT", "SF"], index))
        self.assertEqual(tp.guess_developer("Spitfire Audio", ["OT", "SF"], {}), "SF")
        self.assertIsNone(tp.guess_developer("Serum 2", ["OT", "SF"], {}))

    def test_cue_title(self):
        self.assertEqual(tp.cue_title(Path("/x/1m13 Meditating Through Dimensions-02.cpr")),
                         "1m13 Meditating Through Dimensions")

    def test_save_tags_and_move(self):
        p = self.root / "Instrument/Dark Pad.trackpreset"
        p.write_bytes(preset())
        (self.root / "Instrument/PROJECTS/HG/Dark Pad.trackpreset").write_bytes(preset())
        where = tp.save_tags(p, {"MediaComment": "c"},
                             self.root / "Instrument/PROJECTS/HG/Dark Pad.trackpreset")
        self.assertEqual(where.name, "Dark Pad 2.trackpreset")
        self.assertFalse(p.exists())
        self.assertEqual(tp.read_meta(where.read_bytes())["MediaComment"], "c")
        self.assertEqual(sorted(x.name for x in self.root.rglob(".*")), [])   # no temp files left


class Watcher(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.root = base / "Track Presets"
        for d in ("Instrument/DEVELOPERS/OT", "Instrument/DEVELOPERS/SF", "Instrument/PROJECTS/HG",
                  "Instrument/PROJECTS/33 Days"):
            (self.root / d).mkdir(parents=True)
        (self.root / "Instrument/PROJECTS/HG/Old.trackpreset").write_bytes(
            preset(meta={"MediaProjectName": "Holiguards", "MusicalCategory": "Synth Pad",
                         "MediaType": "TrackPreset|Instrument"}))
        (self.root / "Instrument/DEVELOPERS/OT/Miroire.trackpreset").write_bytes(
            preset(name="Miroire", instrument="SINE Player", body="ot"))
        self.asked, self.logs = [], []
        self.ctx = None
        self.w = pw.PresetWatcher(self.logs.append, ask=lambda m, done: self.asked.append((m, done)),
                                  context=lambda: self.ctx, root=self.root,
                                  index_path=base / "index.json", cfg={},
                                  notify=lambda t, b: self.notes.append((t, b)))
        self.notes = []
        self.w.scan(quiet=True)

    def tearDown(self):
        self.tmp.cleanup()

    def settle(self):
        """Two listings: the first sees the file, the second finds it unchanged."""
        return self.w.scan() + self.w.scan()

    def working_on(self, project, cue="1m13 Meditating Through Dimensions"):
        cpr = Path(f"/Users/x/Documents/PROJECTS/{project}/{cue}/{cue}.cpr")
        self.ctx = {"cpr": cpr, "project": project, "mtime": time.time()}

    def test_startup_indexes_quietly(self):
        self.assertEqual(len(self.w.index), 2)
        self.assertEqual(self.asked, [])

    def test_loose_preset_while_working_on_a_film(self):
        self.working_on("Holiguards")
        p = self.root / "Instrument/Arp.trackpreset"
        p.write_bytes(preset(name="Arp", body="new"))
        self.assertEqual(self.w.scan(), [])             # still settling
        self.assertEqual(self.w.scan(), [("new", p)])
        m, done = self.asked[0]
        self.assertEqual((m["kind"], m["folder"], m["fixed"]), ("project", "HG", False))
        self.assertEqual(m["fields"]["project"], "Holiguards")
        self.assertEqual(m["fields"]["cue"], "1m13 Meditating Through Dimensions")
        self.assertEqual(m["fields"]["author"], tp.AUTHOR_DEFAULT)
        self.assertIn("Synth Pad", m["vocab"]["MusicalCategory"])
        done(dict(kind="project", folder="HG",
                  fields=dict(m["fields"], category="Synth Comp", rating="4", comment="")))
        moved = self.root / "Instrument/PROJECTS/HG/Arp.trackpreset"
        self.assertFalse(p.exists())
        meta = tp.read_meta(moved.read_bytes())
        self.assertEqual(meta["MediaProjectName"], "Holiguards")
        self.assertEqual(meta["MediaTrackTitle"], "1m13 Meditating Through Dimensions")
        self.assertEqual(meta["MusicalCategory"], "Synth Comp")
        self.assertEqual(meta["MediaRating"], 4)
        self.assertEqual(meta["PlugInName"], "Kontakt 8")
        self.assertNotIn("MediaComment", meta)
        self.assertEqual(self.settle(), [])             # our own write isn't a new save
        self.assertEqual(len(self.asked), 1)

    def test_loose_preset_with_no_film_guesses_developer(self):
        self.w.index["x"] = {"kind": "developer", "folder": "OT", "instrument": "SINE Player",
                             "meta": {}, "body": "-", "size": 0, "mtime_ns": 0}
        p = self.root / "Instrument/Legato.trackpreset"
        p.write_bytes(preset(name="Legato", instrument="SINE Player", body="leg"))
        self.settle()
        m, done = self.asked[0]
        self.assertEqual((m["kind"], m["folder"]), ("developer", "OT"))
        self.assertNotIn("project", m["fields"])
        done({"kind": "developer", "folder": "OT", "fields": dict(m["fields"], project="X", cue="Y")})
        meta = tp.read_meta((self.root / "Instrument/DEVELOPERS/OT/Legato.trackpreset").read_bytes())
        self.assertNotIn("MediaProjectName", meta)
        self.assertNotIn("MediaTrackTitle", meta)

    def test_new_film_folder(self):
        self.working_on("Major")
        p = self.root / "Instrument/Bass.trackpreset"
        p.write_bytes(preset(name="Bass", body="b"))
        self.settle()
        m, done = self.asked[0]
        self.assertEqual((m["kind"], m["folder"], m["new_project"]), ("project", "Major", "Major"))
        self.assertIn("Major", m["projects"])
        done({"kind": "project", "folder": "Major", "fields": m["fields"]})
        self.assertTrue((self.root / "Instrument/PROJECTS/Major/Bass.trackpreset").exists())
        self.assertEqual([t for t, _ in self.notes], ["New folder: Major"])

    def test_existing_folder_needs_no_rescan_note(self):
        self.working_on("Holiguards")
        (self.root / "Instrument/Pad.trackpreset").write_bytes(preset(name="Pad", body="pd"))
        self.settle()
        m, done = self.asked[0]
        done({"kind": "project", "folder": "HG", "fields": m["fields"]})
        self.assertEqual(self.notes, [])

    def test_closing_keeps_loose_preset_in_place(self):
        self.working_on("Holiguards")
        p = self.root / "Instrument/Keys.trackpreset"
        p.write_bytes(preset(name="Keys", body="k"))
        self.settle()
        self.asked[0][1](None)
        self.assertTrue(p.exists())
        meta = tp.read_meta(p.read_bytes())
        self.assertEqual(meta["MediaAuthor"], tp.AUTHOR_DEFAULT)
        self.assertNotIn("MediaProjectName", meta)      # a guess isn't written

    def test_saved_into_film_folder_asks_tags_only(self):
        self.working_on("Holiguards")
        p = self.root / "Instrument/PROJECTS/HG/Pulse.trackpreset"
        p.write_bytes(preset(name="Pulse", body="p"))
        self.settle()
        m, done = self.asked[0]
        self.assertTrue(m["fixed"])
        self.assertEqual(m["fields"]["cue"], "1m13 Meditating Through Dimensions")
        done(None)                                      # closed: still Author, Project, cue
        meta = tp.read_meta(p.read_bytes())
        self.assertEqual(meta["MediaProjectName"], "Holiguards")
        self.assertEqual(meta["MediaTrackTitle"], "1m13 Meditating Through Dimensions")

    def test_film_folder_not_being_worked_on_has_no_cue(self):
        self.working_on("33 Days")
        p = self.root / "Instrument/PROJECTS/HG/Pulse.trackpreset"
        p.write_bytes(preset(name="Pulse", body="p"))
        self.settle()
        self.assertNotIn("cue", self.asked[0][0]["fields"])

    def test_moved_in_finder_is_silent(self):
        src = self.root / "Instrument/DEVELOPERS/OT/Miroire.trackpreset"
        dst = self.root / "Instrument/DEVELOPERS/SF/Miroire renamed.trackpreset"
        os.replace(src, dst)
        acts = self.settle()
        self.assertIn(("moved", dst), acts)
        self.assertEqual(self.asked, [])
        self.assertEqual(self.w.index[str(dst)]["folder"], "SF")
        self.assertNotIn(str(src), self.w.index)

    def test_saved_over_puts_lost_tags_back(self):
        p = self.root / "Instrument/PROJECTS/HG/Old.trackpreset"
        time.sleep(0.01)
        p.write_bytes(preset(body="changed track"))      # Cubase's fresh file: no tags
        acts = self.settle()
        self.assertIn(("restored", p), acts)
        meta = tp.read_meta(p.read_bytes())
        self.assertEqual(meta["MusicalCategory"], "Synth Pad")
        self.assertEqual(meta["MediaProjectName"], "Holiguards")
        self.assertEqual(self.asked, [])

    def test_mediabay_edit_is_accepted(self):
        p = self.root / "Instrument/PROJECTS/HG/Old.trackpreset"
        time.sleep(0.01)
        p.write_bytes(tp.write_meta(p.read_bytes(), {"MediaProjectName": "Holiguards"}))  # tag removed
        self.assertIn(("retagged", p), self.settle())
        self.assertNotIn("MusicalCategory", tp.read_meta(p.read_bytes()))

    def test_index_survives_restart(self):
        w2 = pw.PresetWatcher(self.logs.append, ask=None, root=self.root,
                              index_path=self.w.index_path, cfg={})
        self.assertEqual(set(w2.index), set(self.w.index))
        self.assertEqual(json.loads(self.w.index_path.read_text()).keys(), self.w.index.keys())

    def test_unfinished_file_waits(self):
        p = self.root / "Instrument/Half.trackpreset"
        p.write_bytes(preset(body="h")[:200])
        self.settle()
        self.assertEqual(self.asked, [])


class Sync(unittest.TestCase):
    def setUp(self):
        self.root = Path("/TP")
        self.calls = []
        self.s = ps.PresetSync(lambda m: None, self.root, post=self.calls.append, secret="x")
        e = {"type": "Instrument", "kind": "project", "folder": "HG", "name": "Pad", "instrument": "Kontakt 8",
             "effects": ["Pro-Q 4"], "mtime_ns": 1796423988_000_000_000,
             "meta": {"MediaAuthor": "Dmitry Selipanov", "MediaProjectName": "Holiguards", "MediaRating": 4,
                      "MusicalCategory": "Synth Pad", "MediaType": "TrackPreset|Instrument"}}
        self.index = {"/TP/Instrument/PROJECTS/HG/Pad.trackpreset": e,
                      "/TP/Instrument/DEVELOPERS/OT/Leg.trackpreset": dict(e, kind="developer", folder="OT", meta={})}

    def test_row(self):
        r = ps.row_for("/TP/Instrument/PROJECTS/HG/Pad.trackpreset",
                       self.index["/TP/Instrument/PROJECTS/HG/Pad.trackpreset"], self.root)
        self.assertEqual(r["path"], "Instrument/PROJECTS/HG/Pad.trackpreset")
        self.assertEqual((r["project"], r["rating"], r["category"], r["author"]),
                         ("Holiguards", 4, "Synth Pad", "Dmitry Selipanov"))
        self.assertTrue(r["modified_at"].startswith("2026-"))

    def test_full_then_changes_only(self):
        self.assertEqual(self.s.push(self.index), {"upserted": 2, "removed": 0, "full": True})
        self.assertEqual(self.calls[-1], {"sync_id": self.s.sync_id, "finish": 2})
        self.calls.clear()
        self.assertEqual(self.s.push(self.index)["upserted"], 0)
        self.assertEqual(self.calls, [])
        idx = dict(self.index)
        del idx["/TP/Instrument/DEVELOPERS/OT/Leg.trackpreset"]
        idx["/TP/Instrument/PROJECTS/HG/Pad.trackpreset"] = dict(
            self.index["/TP/Instrument/PROJECTS/HG/Pad.trackpreset"], meta={"MediaComment": "new"})
        self.assertEqual(self.s.push(idx), {"upserted": 1, "removed": 1, "full": False})
        self.assertEqual(self.calls[1]["remove"], ["Instrument/DEVELOPERS/OT/Leg.trackpreset"])
        self.assertNotIn("finish", str(self.calls))

    def test_failed_full_sync_is_tried_again_in_full(self):
        def boom(body):
            raise OSError("offline")
        self.s.post = boom
        with self.assertRaises(OSError):
            self.s.push(self.index)
        self.s.post = self.calls.append
        self.assertTrue(self.s.push(self.index)["full"])

    def test_batches(self):
        big = {f"/TP/Instrument/x{i}.trackpreset": dict(self.index["/TP/Instrument/PROJECTS/HG/Pad.trackpreset"])
               for i in range(ps.BATCH + 5)}
        self.s.push(big)
        self.assertEqual([len(c.get("upsert", [])) for c in self.calls], [ps.BATCH, 5, 0])


if __name__ == "__main__":
    unittest.main()
