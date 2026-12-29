"""Check Routing and Sort's Rescan work on the project open in Cubase, never on another cue."""

import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

if "rumps" not in sys.modules:  # menu-bar library: only on the Mac
    try:
        import rumps  # noqa: F401
    except ImportError:
        stub = types.ModuleType("rumps")
        stub.App = object
        stub.MenuItem = lambda *a, **k: None
        stub.timer = lambda *a, **k: (lambda f: f)
        stub.alert = stub.quit_application = lambda *a, **k: None
        sys.modules["rumps"] = stub

import monitor  # noqa: E402
from routing_apply import shows_project  # noqa: E402

LAST, OPEN = Path("/f/1m04 City Pulse Pt II V1.1.cpr"), Path("/f/2m20 Our Own Church.cpr")


def cubase(name, found):
    """folder_sort as Cubase showing `name`, whose saved file is `found`."""
    m = types.ModuleType("folder_sort")
    m.open_project_name = lambda: name
    m.find_cpr = lambda n, hint=None: found
    return mock.patch.dict(sys.modules, {"folder_sort": m})


class ProjectToCheckTests(unittest.TestCase):
    def test_the_open_project_not_the_last_saved_one(self):
        """2m20 (2026-12-29): its save landed a second after the shortcut, so 1m04 was checked."""
        with cubase("2m20 Our Own Church", OPEN), mock.patch.object(monitor, "newest_project", lambda: LAST):
            self.assertEqual(monitor.project_to_check(), (OPEN, ""))

    def test_open_but_never_saved_checks_nothing_else(self):
        with cubase("2m20 Our Own Church", None), mock.patch.object(monitor, "newest_project", lambda: LAST):
            cpr, why = monitor.project_to_check()
        self.assertIsNone(cpr)
        self.assertIn("2m20 Our Own Church", why)

    def test_no_project_window_uses_the_last_saved_one(self):
        with cubase(None, None), mock.patch.object(monitor, "newest_project", lambda: LAST):
            self.assertEqual(monitor.project_to_check(), (LAST, ""))

    def test_a_save_that_lands_during_the_check_is_read_again(self):
        import cpr_routing
        import folder_plan
        with tempfile.TemporaryDirectory() as d:
            cpr, template = Path(d) / "2m20.cpr", Path(d) / "template.cpr"
            cpr.write_bytes(b"old")
            template.write_bytes(b"t")
            seen = []

            def records(data):
                seen.append(data)
                if len(seen) == 1:
                    cpr.write_bytes(b"newer")        # Cubase finishes saving now
                return {}

            with mock.patch.multiple(monitor, project_to_check=lambda: (cpr, ""), notify=mock.Mock(),
                                     routing_template=lambda: template, log=mock.Mock()), \
                    mock.patch.multiple(cpr_routing, routing_records=records, template_records=lambda t: {},
                                        project_issues=lambda *a: [], group_names=lambda b: {}), \
                    mock.patch.object(folder_plan, "read", lambda b: {"tracks": []}):
                monitor.check_routing_now()
        self.assertEqual(seen, [b"old", b"newer"])
        self.assertEqual(monitor.routing_state["status"], "ok")


class FixOutputsTests(unittest.TestCase):
    def test_only_in_the_cue_the_fixes_are_for(self):
        title = "Cubase Pro Project by Dmitry Selipanov - 2m20 Our Own Church"
        self.assertTrue(shows_project(title, "2m20 Our Own Church"))
        self.assertTrue(shows_project(title, None))
        self.assertFalse(shows_project(title, "1m04 City Pulse Pt II V1.1"))


if __name__ == "__main__":
    unittest.main()
