"""Find a Sound's import: the cue's .cpr, and Cubase's file chooser (a stand-in for Cubase here)."""
import os
import tempfile
import unittest
from pathlib import Path

import sound_import as si

FILM = {"id": "d", "title": "33 Days", "cubase_folder_name": None}


def cue(number, title, version="", i="c"):
    return {"id": i, "project_id": "d", "cue_number": number, "title": title, "version": version}


class CueFileTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.addCleanup(self.dir.cleanup)
        self.root = Path(self.dir.name)
        self.n = 0

    def make(self, *paths):
        """Each newer than the one before."""
        for p in paths:
            f = self.root / p
            f.parent.mkdir(parents=True, exist_ok=True)
            f.touch()
            self.n += 1
            os.utime(f, (self.n, self.n))

    def find(self, c, cues=()):
        path, note = si.cue_file(c, FILM, [self.root], cues)
        return path.name, note

    def test_names(self):
        self.assertEqual(si.split_name("1m02 City Pulse V1.1"), ("1m02", "City Pulse", (1, 1)))
        self.assertEqual(si.split_name("4m41 OD V.1.1"), ("4m41", "OD", (1, 1)))
        self.assertEqual(si.split_name("Kto-to Prostit"), ("", "Kto-to Prostit", (1,)))
        self.assertEqual([si.version(x) for x in ("V1", "", "1.0", "V2.10")], [(1,), (1,), (1,), (2, 10)])

    def test_the_current_version_not_the_newest_file(self):
        self.make("33 Days/1m02 City Pulse/1m02 City Pulse.cpr", "33 Days/1m02 City Pulse/1m02 City Pulse V1.1.cpr",
                  "33 Days/1m02 City Pulse/1m02 City Pulse V1.1-01.cpr", "33 Days/1m02 City Pulse/Auto Saves/1m02 City Pulse.cpr",
                  "33 Days/1m021 Other.cpr", "Other Film/1m02 City Pulse V3.cpr")
        self.assertEqual(self.find(cue("1m02", "City Pulse", "V1")), ("1m02 City Pulse.cpr", ""))
        self.assertEqual(self.find(cue("1m02", "City Pulse", "V1.1")), ("1m02 City Pulse V1.1.cpr", ""))
        self.assertEqual(self.find(cue("1m02", "City Pulse")), ("1m02 City Pulse V1.1.cpr", ""))
        name, note = self.find(cue("1m02", "City Pulse", "V2"))
        self.assertEqual((name, note), ("1m02 City Pulse V1.1.cpr", "no file of version V2: newest used"))

    def test_by_number_when_the_title_changed_by_title_when_the_number_did(self):
        self.make("33 Days/1m05 Old Name.cpr", "33 Days/2m09 Chase.cpr")
        self.assertEqual(self.find(cue("1m05", "New Name"))[0], "1m05 Old Name.cpr")
        self.assertEqual(self.find(cue("2m10", "Chase"))[0], "2m09 Chase.cpr")

    def test_never_guesses(self):
        self.make("33 Days/EP1/1m01 Open.cpr", "33 Days/EP2/1m01 Dawn.cpr", "33 Days/3m01 Run.cpr", "33 Days/4m01 Run.cpr")
        two = [cue("1m01", "Open", i="a"), cue("1m01", "Renamed", i="b")]
        self.assertEqual(self.find(two[0], two)[0], "1m01 Open.cpr")
        for c in (two[1], cue("9m01", "Run"), cue("9m02", "")):
            with self.assertRaises(si.Stop):
                self.find(c, two)
        with self.assertRaises(si.Stop):
            si.cue_file(two[0], {"title": "Unknown"}, [self.root])

    def test_a_film_one_folder_down(self):
        self.make("Films/33_Days/1m01 A.cpr")
        self.assertEqual(self.find(cue("1m01", "A"))[0], "1m01 A.cpr")


class FakeCubase:
    """Cubase's import: chooser → its path sheet → Import Options."""

    def __init__(self, **broken):
        self.state, self.text, self.did, self.broken, self.front = "project", None, [], broken, True

    def titles(self):
        return {"project": ["Cubase Pro Project - 1m01"], "chooser": [si.CHOOSER + " with the active one", "x"],
                "reading": [si.READING], "options": [si.DIALOG]}[self.state]

    def in_front(self):
        return self.front

    def to_front(self):
        return True

    def field(self):
        return self.text

    def press(self, *key):
        self.did.append(key)
        if not self.broken.get("no_chooser"):
            self.state = "chooser"

    def go_to_folder(self):
        if not self.broken.get("no_sheet"):
            self.text = "/last/path"

    def select_all(self):
        self.text = ""

    def type(self, ch):
        self.did.append(ch)
        self.text += "?" if self.broken.get("garbles") else ch
        if self.broken.get("leaves") and len(self.did) > 5:
            self.front = False

    def enter(self):
        self.did.append("RETURN")
        if self.text is not None:
            self.text = None
        elif self.state == "chooser":
            self.state = "reading"
        else:
            raise AssertionError("Return outside the file chooser")


class OpenImportTests(unittest.TestCase):
    PATH = Path("/P/33 Days/1m02 Вода й.cpr")

    def run_on(self, ui, key=(17, 0x100)):
        si.open_import(ui, self.PATH, key, sleep=lambda s: None)
        return ui

    def fails(self, ui, **kw):
        with self.assertRaises(si.Stop) as e:
            self.run_on(ui, **kw)
        return e.exception

    def test_types_the_path_and_leaves_import_options_alone(self):
        ui = self.run_on(FakeCubase())
        self.assertEqual(ui.did, [(17, 0x100), *str(self.PATH), "RETURN", "RETURN"])
        self.assertEqual(ui.state, "reading")

    def test_types_nothing_without_the_path_field(self):
        ui = FakeCubase(no_sheet=True)
        self.assertTrue(self.fails(ui).manual)
        self.assertEqual(ui.did, [(17, 0x100)])
        ui = FakeCubase(no_chooser=True)
        self.assertFalse(self.fails(ui).manual)
        self.assertEqual(ui.did, [(17, 0x100)])

    def test_no_return_on_a_wrong_path_or_when_cubase_left_the_front(self):
        for ui in (FakeCubase(garbles=True), FakeCubase(leaves=True)):
            self.assertTrue(self.fails(ui).manual)
            self.assertNotIn("RETURN", ui.did)

    def test_no_keys_at_all_with_an_import_window_open_or_no_key_command(self):
        ui = FakeCubase()
        ui.state = "options"
        self.fails(ui)
        self.assertEqual(ui.did, [])
        self.assertEqual((self.fails(FakeCubase(), key=None).manual), False)

    def test_the_key_command(self):
        keys = {(1, 1): "Import Track Archive", (2, 2): "Export Tracks", (3, 3): "Import Tracks from Project"}
        self.assertEqual(si.import_key(keys), (3, 3))
        self.assertIsNone(si.import_key({(1, 1): "Import Track Archive"}))


if __name__ == "__main__":
    unittest.main()
