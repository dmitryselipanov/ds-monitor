import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

import last_export as le


class LastExportTests(unittest.TestCase):
    def setUp(self):
        d = tempfile.TemporaryDirectory()
        self.addCleanup(d.cleanup)
        self.root = Path(d.name)
        self.projects_dir = self.root / "PROJECTS"
        self.dropbox = self.root / "Dropbox"
        self.projects_dir.mkdir()
        self.dropbox.mkdir()

    def put(self, path, when):
        path = self.root / path
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"x")
        os.utime(path, (when, when))
        return path

    def newest(self, projects=({"dropbox_base_path": "/Film/33 Days"},)):
        def locate(base):
            folder = self.dropbox / base.strip("/")
            if not folder.is_dir():
                raise FileNotFoundError(base)
            return folder
        return le.newest(list(projects), [self.projects_dir], locate)

    def test_regions_and_recordings_never_count(self):
        cue = "PROJECTS/33 Days/Film Score/2m20 Our Own Church"
        mix = self.put(f"{cue}/Mixdown/2m20 Our Own Church V1.1.wav", 100)
        self.put(f"{cue}/Audio/Maya Voc_03.wav", 900)
        self.put(f"{cue}/Edits/Maya Voc_03-01.wav", 900)
        self.put(f"{cue}/Freeze/Pad.wav", 900)
        self.put(f"{cue}/Mixdown/Prev Versions/old.wav", 900)
        self.assertEqual(self.newest(), mix)

    def test_newest_of_dropbox_and_cubase_wins(self):
        self.put("PROJECTS/33 Days/Film Score/2m19 Chaos/Mixdown/2m19 Chaos.wav", 100)
        stem = self.put("Dropbox/Film/33 Days/Mix/Prep/2m20 Our Own Church/2m20 Sax.wav", 200)
        self.put("Dropbox/Film/33 Days/Mix/Prep/2m20 Our Own Church/2m20.mid", 900)
        self.put("Dropbox/Film/33 Days/Mix/Deliveries/1m01 Opening/1m01 MIX.wav", 900)  # the mixer's
        self.assertEqual(self.newest(), stem)
        later = self.put("PROJECTS/Show/Score/EP01/1m02 X/Mixdown/1m02 X.mp3", 300)
        self.assertEqual(self.newest(), later)

    def test_missing_folders_and_offline(self):
        self.assertIsNone(self.newest([]))
        mix = self.put("PROJECTS/33 Days/Film Score/1m01 A/Mixdown/1m01 A.wav", 1)
        self.assertEqual(self.newest([{"dropbox_base_path": "/Film/Gone"}, {"dropbox_base_path": None}]), mix)

    def test_qc_gets_the_newest_stem_export(self):
        stem = self.put("Dropbox/Film/33 Days/Mix/Prep/2m20 A/2m20 A 00_2MIX.wav", 200)
        self.put("Dropbox/Film/33 Days/Rec Prep/2m21 B/2m21 B Click.wav", 300)
        found = le.newest_stems([{"dropbox_base_path": "/Film/33 Days"}], lambda base: self.dropbox / base.strip("/"))
        self.assertEqual(found, stem)
        calls = []
        le.open_in_qc(found.parent, lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(returncode=0))
        self.assertEqual(calls, [["/usr/bin/open", "-a", "DS QC", str(stem.parent)]])

    def test_describe(self):
        stem = self.put("Dropbox/Film/33 Days/Mix/Prep/2m20 A/2m20 A Sax.wav", 200)
        self.assertEqual(le.describe(stem), {"folder": str(stem.parent), "name": "2m20 A", "at": 200})
        self.assertIsNone(le.describe(None))

    def test_reveal_selects_the_file_and_reports_failure(self):
        calls = []
        le.reveal(Path("/a/b.wav"), lambda cmd, **kw: calls.append(cmd) or SimpleNamespace(returncode=0))
        self.assertEqual(calls, [["/usr/bin/open", "-R", "/a/b.wav"]])
        with self.assertRaises(OSError):
            le.reveal(Path("/a"), lambda cmd, **kw: SimpleNamespace(returncode=1, stderr="no"))


if __name__ == "__main__":
    unittest.main()
