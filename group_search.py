"""Finding a group or FX channel by a few letters, for the Routing tab's picker (group_picker.py)."""

import re


def _plain(text: str) -> str:
    return re.sub(r"[\W_]+", " ", text.lower()).strip()


def matches(names: list[str], query: str) -> list[str]:
    """The names holding every word typed, anywhere ("pads low", "12l", "vln hall"; _ counts as a
    space). Those where each word starts a word come first; otherwise names keeps its order."""
    words = _plain(query).split()
    first, rest = [], []
    for name in names:
        plain = _plain(name)
        if all(w in plain for w in words):
            (first if all(f" {w}" in f" {plain}" for w in words) else rest).append(name)
    return first + rest


def offered(menu: list[str], channels: list[str]) -> list[str]:
    """What a picker lists: the row's own menu (likely groups first), then every other group and
    FX channel of the project by name."""
    return list(dict.fromkeys(list(menu) + sorted(set(channels) - set(menu), key=str.lower)))


def shorten(name: str, room: float, width) -> str:
    """name with its middle cut to fit room, so DRY, HALL and ROOM stay readable. width(text): its
    width when drawn."""
    if width(name) <= room:
        return name
    for n in range(len(name) - 1, 1, -1):
        cut = name[:(n + 1) // 2].rstrip() + "…" + name[-(n // 2):].lstrip()
        if width(cut) <= room:
            return cut
    return "…"
