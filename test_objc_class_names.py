"""Objective-C class names are global to the app: two NSObject/NSView subclasses with the same
name in different modules make the second module fail to load ("… is overriding existing
Objective-C class"; the Routing and Sort panel fell back to a plain alert, 2026-12-10)."""
import re
import unittest
from collections import Counter
from pathlib import Path


class ClassNameTests(unittest.TestCase):
    def test_every_objc_class_name_is_used_once(self):
        names = Counter()
        where = {}
        for f in Path(__file__).parent.glob("*.py"):
            if f.name.startswith("test_"):
                continue
            for m in re.finditer(r"^class (\w+)\((NS\w+|_Flipped|_TrackList|_FixList|dw\._TrackSearch)\)", f.read_text(), re.M):
                names[m.group(1)] += 1
                where.setdefault(m.group(1), []).append(f.name)
        dup = {n: where[n] for n, c in names.items() if c > 1}
        self.assertEqual(dup, {})


if __name__ == "__main__":
    unittest.main()
