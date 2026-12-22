"""Which rows of the Tracks with Data panel are ticked, and how clicks, drags and keys change
that. No AppKit here.

A click flips a row; dragging on from it gives every row passed the same state (so a drag
that starts on a ticked row unticks), and dragging back restores what was there before.
Shift extends from the last row flipped, or from the keyboard cursor.
"""


class Picker:
    def __init__(self, n: int):
        self.on = [False] * n
        self.cursor = None        # the keyboard's row
        self.anchor = None        # where a range starts
        self.value = True         # what a range gives its rows
        self.base = None          # the ticks before the range, to restore what it leaves

    def _range(self, i):
        lo, hi = sorted((self.anchor, i))
        self.on = list(self.base)
        self.on[lo:hi + 1] = [self.value] * (hi - lo + 1)
        self.cursor = i

    def press(self, i: int, shift: bool = False):
        """The mouse went down on row i."""
        if shift and (self.anchor if self.anchor is not None else self.cursor) is not None:
            self._extend(i)
            return
        self.anchor = self.cursor = i
        self.value = not self.on[i]
        self.base = list(self.on)
        self._range(i)

    def drag(self, i: int):
        if self.anchor is not None:
            self._range(i)

    def _extend(self, i):
        if self.anchor is None:                  # first shift after plain cursor moves
            self.anchor, self.value = self.cursor, True
        if self.base is None:
            self.base = list(self.on)
        self._range(i)

    def move(self, step: int, shift: bool = False):
        """Arrow, page, Home and End keys: step rows (clamped to the list)."""
        if not self.on:
            return
        last = len(self.on) - 1
        if self.cursor is None:                  # the first key lands on an end of the list
            i = 0 if step > 0 else last
        else:
            i = max(0, min(last, self.cursor + step))
        if shift:
            if self.cursor is None:
                self.cursor = i
            self._extend(i)
        else:
            self.cursor, self.anchor, self.base = i, None, None

    def toggle(self):
        """Space."""
        if self.cursor is not None:
            self.anchor = None
            self.press(self.cursor)

    def set_all(self, on: bool):
        self.on = [on] * len(self.on)
        self.anchor = self.base = None

    def section(self, first: int, end: int):
        """A heading: all of its rows, or none if all were ticked."""
        self.on[first:end] = [not all(self.on[first:end])] * (end - first)
        self.anchor = self.base = None


def matches(name: str, query: str) -> bool:
    """Every word typed is somewhere in the name, in any order; capitals don't matter."""
    name = name.casefold()
    return all(word in name for word in query.casefold().split())


class SearchPicker(Picker):
    """A Picker over the rows a search leaves. Clicks, ranges and ⌘A only reach the rows shown;
    rows the search hides keep their ticks."""

    def __init__(self, names: list[str]):
        super().__init__(len(names))
        self.names = names
        self.shown = list(range(len(names)))     # the row behind each position in `on`
        self._ticks = [False] * len(names)

    def ticks(self) -> list[bool]:
        """Every row's tick, hidden ones too."""
        for i, on in zip(self.shown, self.on):
            self._ticks[i] = on
        return list(self._ticks)

    def search(self, query: str):
        ticks = self.ticks()
        self.shown = [i for i, name in enumerate(self.names) if matches(name, query)]
        self.on = [ticks[i] for i in self.shown]
        self.cursor = self.anchor = self.base = None

    def hidden_ticks(self) -> int:
        return sum(self.ticks()) - sum(self.on)
