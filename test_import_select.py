import unittest

from import_select import Skip, Stop, groups, matching, select, stitch


class FakeDialog:
    """Cubase's dialog as select() sees it: a search that narrows the list (ticked tracks stay
    in the results), a list that shows `page` rows at a time, and checkboxes."""

    def __init__(self, names, page=5, focus=True):
        self.names, self.page, self.focus = names, page, focus
        self.query, self.top, self.ticked, self.typed = "", 0, set(), []

    # frame
    search_box, clear_button, list_middle = "box", "clear", "list"
    list_top, list_bottom, scale = 0, 100, 1

    def _results(self):
        return [i for i, n in enumerate(self.names)
                if self.query.lower() in n.lower() or i in self.ticked]

    def look(self, wait=0):
        return self

    def glance(self, wait=0):
        return self

    def unchanged(self, f):
        return True

    def search_focused(self):
        return self.focus

    def search_text(self):
        return self.query

    def scrolls(self):
        return len(self._results()) > self.page

    def rows(self):
        return [{"text": self.names[i], "y": i}
                for i in self._results()[self.top:self.top + self.page]]

    def checked(self, y):
        return y in self.ticked

    def checkbox(self, y):
        return ("check", y)

    # events
    def click(self, point):
        if point == "clear":
            self.query, self.top = "", 0
        elif isinstance(point, tuple):
            self.ticked ^= {point[1]}

    def type(self, text):
        self.typed.append(text)
        self.query += text

    def scroll(self, point, points):
        end = max(0, len(self._results()) - self.page)
        self.top = 0 if points > 0 else min(end, self.top + 2)

    def picked(self):
        return sorted(self.names[i] for i in self.ticked)


class SelectTests(unittest.TestCase):
    def test_ticks_the_exact_names_only(self):
        ui = FakeDialog(["PRIM Vln Sus", "PRIM Vln Sus (D)", "PRIM Vln Arp"])
        out = select(ui, ["PRIM Vln Sus", "PRIM Vln Arp"])
        self.assertEqual(out["done"], ["PRIM Vln Sus", "PRIM Vln Arp"])
        self.assertEqual(ui.picked(), ["PRIM Vln Arp", "PRIM Vln Sus"])
        self.assertEqual((out["skipped"], out["stopped"], ui.query), ([], "", ""))

    def test_an_already_ticked_track_stays_ticked(self):
        ui = FakeDialog(["Rhodes"])
        ui.ticked = {0}
        self.assertEqual(select(ui, ["Rhodes"])["done"], ["Rhodes"])
        self.assertEqual(ui.picked(), ["Rhodes"])

    def test_leaves_duplicates_and_missing_names_alone(self):
        ui = FakeDialog(["Oboe I Trills", "Oboe I Trills", "Cello 1"])
        out = select(ui, ["Oboe I Trills", "Harp", "Cello 1"])
        self.assertEqual(out["done"], ["Cello 1"])
        self.assertEqual(out["skipped"], [("Oboe I Trills", "2 rows have that name"),
                                          ("Harp", "not found")])
        self.assertEqual(ui.picked(), ["Cello 1"])

    def test_scrolls_a_long_result_and_sees_a_duplicate_further_down(self):
        names = [f"Take {c}" for c in "ABCDEFGHJKMN"] + ["Take C"]
        ui = FakeDialog(names)
        out = select(ui, ["Take M", "Take C"])
        self.assertEqual(out["done"], ["Take M"])
        self.assertEqual(out["skipped"], [("Take C", "2 rows have that name")])
        self.assertEqual(ui.picked(), ["Take M"])

    def test_types_nothing_if_the_search_box_has_no_cursor(self):
        ui = FakeDialog(["Rhodes"], focus=False)
        out = select(ui, ["Rhodes"])
        self.assertIn("cursor", out["stopped"])
        self.assertEqual((ui.typed, ui.picked()), ([], []))

    def test_a_stop_ends_the_run(self):
        ui = FakeDialog(["A one", "B two"])

        def click(point):
            raise Stop("Stopped because the mouse was moved.")
        ui.click = click
        out = select(ui, ["A one", "B two"])
        self.assertEqual(out["stopped"], "Stopped because the mouse was moved.")
        self.assertEqual(out["done"], [])


class GroupTests(unittest.TestCase):
    def test_neighbours_with_the_same_start_share_a_search(self):
        self.assertEqual(groups(["Flute I Legato", "Flute I Runs", "Flute II Runs", "Rhodes"]),
                         [("Flute", ["Flute I Legato", "Flute I Runs", "Flute II Runs"]),
                          ("Rhodes", ["Rhodes"])])
        self.assertEqual(groups(["SF A", "SF B"]), [("SF A", ["SF A"]), ("SF B", ["SF B"])])

    def test_one_search_for_a_group_in_view(self):
        ui = FakeDialog(["PRIM Vln Sus", "PRIM Vln Sus (D)", "PRIM Vln Arp"])
        out = select(ui, ["PRIM Vln Sus", "PRIM Vln Arp"])
        self.assertEqual(ui.typed, ["PRIM Vln"])
        self.assertEqual(ui.picked(), ["PRIM Vln Arp", "PRIM Vln Sus"])
        self.assertEqual(len(out["done"]), 2)

    def test_a_group_too_long_to_see_is_searched_one_by_one(self):
        names = [f"Take {c}" for c in "ABCDEFGH"]
        ui = FakeDialog(names)
        out = select(ui, ["Take A", "Take B"])
        self.assertEqual(ui.typed, ["Take", "Take A", "Take B"])
        self.assertEqual(out["done"], ["Take A", "Take B"])


class NoRepeatSearchTests(unittest.TestCase):
    def test_a_similar_name_in_view_is_ticked_without_its_own_search(self):
        ui = FakeDialog(["SF Snares", "SF Snares-Field"])
        out = select(ui, ["SF Snares", "SF Snares-Field"])
        self.assertEqual(ui.typed, ["SF Snares"])
        self.assertEqual(ui.picked(), ["SF Snares", "SF Snares-Field"])
        self.assertEqual(len(out["done"]), 2)

    def test_a_track_showing_as_ticked_is_not_searched_for(self):
        ui = FakeDialog(["Rhodes", "Celesta"])
        ui.ticked = {1}                          # stays listed in every search
        out = select(ui, ["Rhodes", "Celesta"])
        self.assertEqual(ui.typed, ["Rhodes"])
        self.assertEqual(sorted(out["done"]), ["Celesta", "Rhodes"])
        self.assertEqual(ui.picked(), ["Celesta", "Rhodes"])

    def test_the_same_text_is_not_typed_twice(self):
        names = [f"Pad {c}" for c in "ABCDEFGH"]
        ui = FakeDialog(["Pad"] + names)          # "Pad" alone is also the group's search
        out = select(ui, ["Pad", "Pad B"])
        self.assertEqual(ui.typed.count("Pad"), 1)
        self.assertEqual(out["done"], ["Pad", "Pad B"])


class SearchBoxReadingTests(unittest.TestCase):
    def reading(self, name, misread):
        ui = FakeDialog([name])
        ui.search_text = lambda: misread if ui.query else ""
        return ui, select(ui, [name])

    def test_the_cursor_spoiling_the_last_character(self):
        ui, out = self.reading("Piano H910", "Piano H919")
        self.assertEqual((out["done"], out["stopped"]), (["Piano H910"], ""))
        self.assertEqual(ui.picked(), ["Piano H910"])

    def test_other_text_in_the_box_still_stops(self):
        ui, out = self.reading("Piano H910", "Mid Atmo")
        self.assertIn("search box reads", out["stopped"])
        self.assertEqual(ui.picked(), [])


class RowTests(unittest.TestCase):
    def test_icon_junk_in_front_of_a_name(self):
        rows = [{"text": "itfo ENGLISH HORN"}, {"text": "• SAS"}, {"text": "PRIM Vln Sus"}]
        self.assertEqual(matching(rows, "English Horn"), [0])
        self.assertEqual(matching(rows, "SAS"), [1])
        self.assertEqual(matching(rows, "Vln Sus"), [])

    def test_stitch_drops_the_overlap_and_refuses_a_gap(self):
        r = lambda *t: [{"text": x} for x in t]
        self.assertEqual(stitch(r("a", "b", "c"), r("b", "c", "d")), r("a", "b", "c", "d"))
        with self.assertRaises(Skip):
            stitch(r("a", "b"), r("x", "y"))


if __name__ == "__main__":
    unittest.main()
