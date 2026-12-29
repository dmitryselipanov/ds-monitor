"""Show Last Export: the newest audio Cubase exported, selected in Finder. Check Last Export in QC:
the folder of the newest stem export, opened in DS QC.

It looks only where exports go, so recordings and audio regions in a project's Audio folder never
count:
- the project's Dropbox folders in DROPBOX_ROOTS (stems and materials, one folder per cue)
- Mixdown, Stems and Bounces folders in PROJECTS

The newest by modification time wins; renaming a file keeps that time. Files are only listed, never
opened, so online-only ones stay online.
"""

from __future__ import annotations

import os
import subprocess
from pathlib import Path

from cue_colors import OLD_DIRS, SKIP_DIRS
from video_publisher import local_dropbox_project

AUDIO = {".wav", ".aif", ".aiff", ".aifc", ".mp3", ".m4a", ".flac"}
DROPBOX_ROOTS = ("Mix/Prep", "Rec Prep", "Orchestration/Prep")
EXPORT_DIRS = {"mixdown", "stems", "bounces"}
MAX_DEPTH = 5  # {Project}/{Film Score}/{EP01}/{cue}/Mixdown


def _scan(folder: Path) -> list[os.DirEntry]:
    try:
        with os.scandir(folder) as entries:
            return [e for e in entries if not e.name.startswith(".")]
    except OSError:
        return []  # gone, or not readable: the other folders still count


def export_folders(root: Path, depth: int = 1):
    """The folders in EXPORT_DIRS under a PROJECTS folder, without entering Audio and the like."""
    for e in _scan(root):
        if not e.is_dir(follow_symlinks=False):
            continue
        if e.name.lower() in EXPORT_DIRS:
            yield Path(e.path)
        elif depth < MAX_DEPTH and e.name.lower() not in SKIP_DIRS:
            yield from export_folders(Path(e.path), depth + 1)


def audio_files(folder: Path):
    """(modified, path) of each audio file in a folder and its subfolders, old versions left out."""
    for e in _scan(folder):
        try:
            if e.is_dir(follow_symlinks=False):
                if e.name.lower() not in OLD_DIRS:
                    yield from audio_files(Path(e.path))
            elif e.is_file(follow_symlinks=False) and Path(e.name).suffix.lower() in AUDIO:
                yield e.stat(follow_symlinks=False).st_mtime, e.path
        except OSError:
            continue  # replaced by the export while we looked


def newest(projects: list[dict], watch_dirs: list[Path], locate=local_dropbox_project,
           roots=DROPBOX_ROOTS) -> Path | None:
    folders = [f for root in watch_dirs for f in export_folders(root)]
    for p in projects:
        base = (p.get("dropbox_base_path") or "").strip()
        if not base.strip("/"):
            continue
        try:
            project_dir = locate(base)
        except (FileNotFoundError, ValueError):
            continue  # not synced to this Mac
        folders += [project_dir / name for name in roots]
    found = max((f for folder in folders for f in audio_files(folder)), default=None)
    return Path(found[1]) if found else None


def newest_stems(projects: list[dict], locate=local_dropbox_project) -> Path | None:
    """The newest file in a Mix/Prep folder: a mix in a Mixdown folder has no stems to check."""
    return newest(projects, [], locate, ("Mix/Prep",))


def describe(path: Path | None) -> dict | None:
    """What DS QC shows about the last export: its folder, the cue's name, and when (seconds)."""
    return path and {"folder": str(path.parent), "name": path.parent.name, "at": path.stat().st_mtime}


def open_in_qc(folder: Path, run=subprocess.run) -> None:
    """DS QC (2.0.6 or later) loads the folder: 00_2MIX as the reference, the rest as stems. It waits
    for a running export itself. An older DS QC only comes to the front."""
    r = run(["/usr/bin/open", "-a", "DS QC", str(folder)], capture_output=True, text=True, timeout=20)
    if r.returncode:
        raise OSError(r.stderr.strip() or "DS QC couldn't open it")


def reveal(path: Path, run=subprocess.run) -> None:
    """Open the file's folder in Finder with the file selected."""
    r = run(["/usr/bin/open", "-R", str(path)], capture_output=True, text=True, timeout=20)
    if r.returncode:
        raise OSError(r.stderr.strip() or "Finder couldn't show it")
