import unittest

import front


class Stop(Exception):
    pass


class Tool:
    pass


class KeepFrontTests(unittest.TestCase):
    def test_nothing_to_do_when_cubase_is_in_front(self):
        t = Tool()
        front.keep_front(t, 42, Stop, front=lambda: 42, bring=lambda pid: self.fail("not needed"))
        self.assertFalse(hasattr(t, "refocused"))

    def test_brings_it_back_and_goes_on(self):
        t = Tool()
        front.keep_front(t, 42, Stop, front=lambda: 7, bring=lambda pid: True)
        self.assertEqual(t.refocused, 1)

    def test_stops_when_it_cant_be_brought_back(self):
        with self.assertRaises(Stop) as e:
            front.keep_front(Tool(), 42, Stop, front=lambda: 7, bring=lambda pid: False)
        self.assertIn("couldn't be brought back", str(e.exception))

    def test_stops_after_too_many_times(self):
        t = Tool()
        for _ in range(front.TRIES):
            front.keep_front(t, 42, Stop, front=lambda: 7, bring=lambda pid: True)
        with self.assertRaises(Stop) as e:
            front.keep_front(t, 42, Stop, front=lambda: 7, bring=lambda pid: True)
        self.assertIn("kept leaving the front", str(e.exception))


class BringTests(unittest.TestCase):
    def test_system_events_when_asking_macos_isnt_enough(self):
        state = {"front": 7, "asked": [], }
        def activate(pid):
            state["asked"].append("activate")          # refused: stays 7
        def system_events(pid):
            state["asked"].append("system events")
            state["front"] = pid
        ok = front.bring_to_front(42, front=lambda: state["front"], activate=activate,
                                  system_events=system_events)
        self.assertTrue(ok)
        self.assertEqual(state["asked"], ["activate", "system events"])

    def test_already_in_front(self):
        self.assertTrue(front.bring_to_front(42, front=lambda: 42,
                                             activate=lambda p: self.fail("not needed")))


if __name__ == "__main__":
    unittest.main()
