"""The saved .cpr of a project by its name, looked for in the watched folders themselves.

Spotlight was asked before, but it may not index ~/Documents (2026-12-29: it knew none of the 124
projects there), and then a cue being opened wasn't checked at all.
"""

import os
import re
import unicodedata
from pathlib import Path

roots = [Path.home() / "Documents" / "PROJECTS"]      # monitor.py sets this to every watched folder

# project folders hold thousands of audio and video files: these aren't walked into
SKIP_DIRS = {"audio", "edits", "images", "mixdown", "video exports", "auto saves", "freeze",
             "track pictures", "fades", "presets", "stems", "bounces", "video", "renders"}
BACKUP = re.compile(r"-\d{2}\.cpr$")                   # Cubase's numbered backups


def projects(folders=None):
    """Every saved project in the folders, without backups and autosaves."""
    for root in roots if folders is None else folders:
        for d, dirs, files in os.walk(root):
            dirs[:] = [x for x in dirs if not x.startswith(".") and x.lower() not in SKIP_DIRS]
            for f in files:
                if f.endswith(".cpr") and not BACKUP.search(f):
                    yield Path(d) / f


def newest(paths) -> Path | None:
    best, best_m = None, -1.0
    for p in paths:
        try:
            m = p.stat().st_mtime
        except OSError:
            continue
        if m > best_m:
            best, best_m = p, m
    return best


def saved_as(name: str, folders=None) -> Path | None:
    """The newest saved project called `name`. (é can be stored as one character or two.)"""
    plain = lambda t: unicodedata.normalize("NFC", t)
    want = plain(name) + ".cpr"
    return newest(p for p in projects(folders) if plain(p.name) == want)
