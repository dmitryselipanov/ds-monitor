import unittest

import track_list as tl

FOLDERS = {"WW", "S+A PRIM", "STRINGS", "SYNTHETICS & DESIGN", "SYNTH PAD & LEAD", "BAND"}
TRACKS = {"PRIM Oboe", "Mid Atmo", "Pitched Air", "Rhodes"}


def item(text, x, y):
    return (text, 1.0, (x, y, 20 * len(text), 24))


def screen(*rows):
    """rows of (number or None, name, level), one every 46 px, as Vision reads them."""
    found = []
    for i, (number, name, level) in enumerate(rows):
        y = 400 + i * 46
        if number:
            found.append(item(str(number), 700, y))
        found.append(item("M", 760 + level * 23, y))
        found.append(item(name, 864 + level * 23, y))
    return found


def names(rs):
    return [("  " * r["level"]) + ("[F] " if r["folder"] else "") + r["name"] for r in rs]


class RowTests(unittest.TestCase):
    def test_levels_folders_and_misreads(self):
        found = screen((None, "WW", 0), (None, "S+A DRIM", 1), ("31", "PRIM Oboe", 2),
                       (None, "SYNTHETICS & DESIGN", 0), (None, "SYNTH PAD & LEAD", 1),
                       ("393", "Mid Atmo", 2), ("1507", "Pitched Air", 0))
        rs = tl.rows(found, 2.0, FOLDERS, TRACKS)
        self.assertEqual(names(rs), ["[F] WW", "  [F] S+A PRIM", "    PRIM Oboe",
                                     "[F] SYNTHETICS & DESIGN", "  [F] SYNTH PAD & LEAD",
                                     "    Mid Atmo", "Pitched Air"])
        self.assertEqual([r["name"] for r in tl.loose(rs)], ["Pitched Air"])

    def test_buttons_glued_to_names_and_two_reads_of_one_row(self):
        found = screen((None, "WW", 0), ("393", "Mid Atmo", 2))
        found[-1] = item("S Mid Atmo", 864 + 2 * 23 - 40, found[-1][2][1])  # "S" read with it
        found += screen((None, "BAND", 0))[:0]
        found.append(item("Ditohod Air", 864, 600))
        found.append(item("Pitched Air", 866, 601))                          # the other band
        found.append(item("M", 760, 600))
        found.append(item("1507", 700, 600))
        rs = tl.rows(found, 2.0, FOLDERS, TRACKS, x0=864)
        self.assertEqual(names(rs), ["[F] WW", "    Mid Atmo", "Pitched Air"])

    def test_stray_text_is_left_out(self):
        found = screen((None, "WW", 0), ("31", "PRIM Oboe", 1)) + [item("59 / 1879", 900, 300)]
        self.assertEqual(len(tl.rows(found, 2.0, FOLDERS, TRACKS)), 2)

    def test_pairing_tolerates_a_misread_and_keeps_order(self):
        rs = [{"name": "Pltched Air"}, {"name": "Unknown"}, {"name": "Rhodes"}]
        moves = [{"name": "Rhodes"}, {"name": "Pitched Air"}, {"name": "Rhodes"}]
        self.assertEqual([(r["name"], m["name"]) for r, m in tl.pair(rs, moves)],
                         [("Pltched Air", "Pitched Air"), ("Rhodes", "Rhodes")])


if __name__ == "__main__":
    unittest.main()
