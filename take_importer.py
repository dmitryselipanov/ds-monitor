"""Takes auto-import: Takes Inbox → cue project → Track Archive.

Vault: 10 Projects/DS Scoring/Takes Auto-Import - Spec.

When a Musiversal session's takes are ready, the DS Scoring Worker stores a delivery
("waiting_download") and asks Dmitry on Telegram to download the zip into Dropbox › Takes
Inbox. This module, run by monitor.py every minute:

  1. sees a zip in the Takes Inbox that has finished syncing,
  2. matches its name to a waiting delivery (Worker /takes/waiting) and claims it (/takes/claim),
  3. extracts it (zips inside zips; audio only) into PROJECTS/_takes_staging/<delivery id>/,
  4. files the takes in the cue's Cubase project, Audio/Takes/<Instrument> - <Player> <date>/:
     the untouched files in _original/, renamed working copies next to them, delivery.json,
  5. works out where each take starts (no audio analysis): the same length as a guide → bar 1;
     a BWF stamp of 0 or of the cue's bar 1 → bar 1; anything else → bar 1, "position unknown",
  6. stamps the working copies with the cue's bar-1 timecode (BWF counts from midnight),
  7. writes a Track Archive next to them: one track per take set (Musiversal's "_1" files are a
     second track), the engineer's comp on the first lane, every take on its own lane, output
     to the instrument's section DRY bus,
  8. reports back (/takes/update); the Worker sends the "takes in" Telegram message.

Never overwrites or deletes takes; the zip is moved to Takes Inbox/_done (or _failed), never
deleted. Everything under Audio/Takes, _takes_staging and the Takes Inbox is invisible to
DS Monitor's XML watcher (is_takes_path), so the archive isn't slimmed or pushed.

Settings in ~/.ds-monitor-config.json (all optional):
  "takes_inbox": "~/Library/CloudStorage/Dropbox-Personal/Takes Inbox"
  "takes_downloads": "~/Downloads"            also pick up Musiversal zips there (false: off)
  "takes_length_tolerance": [-1.0, 2.0]       seconds a take may be shorter/longer than a guide
  "takes_buses": {"flute": "01a_WW MELODY DRY"}  instrument → output bus (lower-case keys)
  "takes_preproduction_folder": "Pre-Production"  where theme projects live in a project folder
"""

from __future__ import annotations

import copy
import hashlib
import io
import json
import os
import re
import shutil
import struct
import time
import zipfile
import xml.etree.ElementTree as E
from fractions import Fraction
from pathlib import Path

from bwf_check import DEFAULT_RATE, RATES, TC_RE, normalize_rate

WATCH_ROOT = Path.home() / "Documents" / "PROJECTS"
DEFAULT_INBOX = Path.home() / "Library" / "CloudStorage" / "Dropbox-Personal" / "Takes Inbox"
DEFAULT_DOWNLOADS = Path.home() / "Downloads"
STAGING_NAME = "_takes_staging"
TEMPLATE = Path(__file__).with_name("takes_archive_template.xml")
WORKER_URL = "https://ds-note-worker.drumadima.workers.dev/takes/"
CONFIG_PATH = Path.home() / ".ds-monitor-config.json"

AUDIO_EXT = {".wav", ".aif", ".aiff", ".bwf"}
JUNK = re.compile(r"^(\._.*|\.DS_Store|Thumbs\.db)$", re.I)
PPQ = 480
SETTLE_SECONDS = 45            # a zip must be unchanged this long (Dropbox still syncing)
NO_MATCH_GIVE_UP = 2 * 3600    # a zip no delivery matches: Telegram after this long
DEFAULT_TOLERANCE = (-1.0, 2.0)  # Musiversal bounces are ~0.46 s shorter than the guide
# A recorded player's output: the melody (or the player's own) DRY group of the instrument's family in
# Dmitry's orchestral template (vault: Cubase Orchestral Template › Template Structure and Setup; the same
# group names DS Scoring maps back to instruments). Checked in order, first word match wins, so "English
# horn" is a woodwind before "horn" is brass and "bass guitar" isn't a double bass. Exact names in
# ~/.ds-monitor-config.json "takes_buses" ({"oboe": "…"}) win over these; no match → Cubase's default output.
BUS_RULES = [
    (r"backing vocal|\bbgv|\bbvs?\b", "13g_VOX BGV DRY"),
    (r"choir|solo voice|soprano|mezzo|\balto voice|tenor voice", "08a_CHOIR MELODY DRY"),
    (r"vocal|\bvox\b|voice|singer", "13f_VOX LEAD DRY"),
    (r"bass guitar|electric bass|\bbass gtr", "13b_BASS GTR DRY"),
    (r"electric guitar|\bgtr el|\bel(ectric)? gtr", "13c_GTR EL DRY"),
    (r"guitar|\bgtr\b|nylon|ukulele|mandolin|banjo", "13d_GTR AC DRY"),
    (r"drum ?kit|drum ?set|\bdrums\b", "13a_KIT DRY"),
    (r"rhodes|wurli|organ|clav|electric piano|\bkeys\b", "13e_KEYS DRY"),
    (r"english horn|cor anglais|flute|piccolo|oboe|clarinet|bassoon|recorder|sax|whistle|duduk|bansuri|shakuhachi|\bfife\b", "01a_WW MELODY DRY"),
    (r"horn|trumpet|cornet|flugel|trombone|tuba|euphonium|cimbasso|sackbut|brass", "02a_BRS MELODY DRY"),
    (r"violin|viola|cello|double bass|contrabass|\bbass solo|fiddle|erhu|string", "07g_STR CHAMBER MELODY DRY"),
    (r"harp", "05a_HARP DRY"),
    (r"piano", "06a_PIANO DRY"),
]
DEFAULT_BUSES: dict[str, str] = {}

BEXT_SIZE = 602                # BWF v1 bext body: description … coding history (empty)
BEXT_TIME_REFERENCE = 338


# ── Paths ──────────────────────────────────────────────────────────────────────

def is_takes_path(path) -> bool:
    """True for anything this importer owns: …/Audio/Takes/…, …/_takes_staging/…, the Takes Inbox.
    DS Monitor's XML watcher skips these, so a generated archive is never slimmed or pushed."""
    parts = [p.lower() for p in Path(path).parts]
    if STAGING_NAME in parts or "takes inbox" in parts:
        return True
    return any(a == "audio" and b == "takes" for a, b in zip(parts, parts[1:]))


def config() -> dict:
    try:
        return json.loads(CONFIG_PATH.read_text()) if CONFIG_PATH.exists() else {}
    except Exception:
        return {}


def natural_key(s: str):
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", s)]


# ── Matching a zip to a delivery ───────────────────────────────────────────────

MUSIVERSAL_ZIP = re.compile(r"^(\d{4}-\d{2}-\d{2})-(\d+)-(.+)\.zip$", re.I)


def parse_zip_name(name: str) -> dict | None:
    """'2026-11-16-271990-1m02 City Pulse-Yuri Villar-Flute.zip' → date, session no and the
    rest ('<song>-<player>-<instrument>'; song and player may contain hyphens)."""
    m = MUSIVERSAL_ZIP.match(name)
    return {"date": m.group(1), "session_no": m.group(2), "rest": m.group(3)} if m else None


def match_deliveries(name: str, deliveries: list[dict]) -> list[dict]:
    """The waiting deliveries a Musiversal zip can be: same date, ends in -<player>-<instrument>.
    Several → the one whose song line is the start of the name too."""
    z = parse_zip_name(name)
    if not z:
        return []
    rest = z["rest"].lower()
    found = [d for d in deliveries if d.get("status") == "waiting_download"
             and str(d.get("session_date") or "")[:10] == z["date"]
             and d.get("player") and d.get("instrument")
             and rest.endswith(f"-{d['player']}-{d['instrument']}".lower())]
    if len(found) > 1:
        exact = [d for d in found if rest == f"{d.get('cue_label') or ''}-{d['player']}-{d['instrument']}".lower()]
        found = exact or found
    return found


def match_manual(name: str, deliveries: list[dict]) -> list[dict]:
    """A zip or folder that isn't a Musiversal download: the waiting /rec delivery (source telegram).
    Several waiting → the one whose cue number (or theme name) is in the name."""
    if MUSIVERSAL_ZIP.match(name):
        return []  # a Musiversal zip waits for its own email
    found = [d for d in deliveries if d.get("status") == "waiting_download" and d.get("source") not in (None, "musiversal")]
    if len(found) > 1:
        low = name.lower()
        named = [d for d in found if (d.get("cue_number") and re.search(rf"(?<![0-9a-z]){re.escape(d['cue_number'].lower())}(?![0-9a-z])", low))
                 or (d.get("theme_name") and d["theme_name"].lower() in low)]
        found = named or found
    return found


# ── Extracting ─────────────────────────────────────────────────────────────────

def extract_audio(zip_path: Path, dest: Path) -> list[Path]:
    """Every audio file in the zip (or folder), and in zips inside it, written flat into dest (names
    only, so nothing can escape dest). Mac resource forks and .DS_Store are skipped."""
    dest.mkdir(parents=True, exist_ok=True)
    out: list[Path] = []

    def target_for(name: str) -> Path:
        target, n = dest / name, 2
        while target.exists():
            target = dest / f"{Path(name).stem} ({n}){Path(name).suffix}"
            n += 1
        return target

    def walk(zf: zipfile.ZipFile, depth: int):
        bad = zf.testzip()
        if bad is not None:
            raise ValueError(f"damaged zip entry: {bad}")
        for info in zf.infolist():
            if info.is_dir() or "__MACOSX" in Path(info.filename).parts:
                continue
            name = Path(info.filename).name
            if not name or JUNK.match(name):
                continue
            ext = Path(name).suffix.lower()
            if ext == ".zip" and depth < 3:
                with zf.open(info) as f:
                    walk(zipfile.ZipFile(io.BytesIO(f.read())), depth + 1)
            elif ext in AUDIO_EXT:
                target = target_for(name)
                with zf.open(info) as src, open(target, "wb") as dst:
                    shutil.copyfileobj(src, dst, 1 << 20)
                out.append(target)

    if zip_path.is_dir():  # a folder dropped into the Takes Inbox
        for f in sorted(zip_path.rglob("*"), key=lambda p: natural_key(str(p))):
            if not f.is_file() or "__MACOSX" in f.parts or JUNK.match(f.name):
                continue
            if f.suffix.lower() == ".zip":
                with zipfile.ZipFile(f) as zf:
                    walk(zf, 1)
            elif f.suffix.lower() in AUDIO_EXT:
                target = target_for(f.name)
                shutil.copy2(f, target)
                out.append(target)
    else:
        with zipfile.ZipFile(zip_path) as zf:
            walk(zf, 0)
    return sorted(out, key=lambda p: natural_key(p.name))


ALT_SUFFIX = re.compile(r"^(?P<base>.*?)(?P<alt>_\d+)$")
COMP_WORD = re.compile(r"(?<![a-z])comp", re.I)


def group_takes(files: list[Path]) -> list[dict]:
    """Take sets and take numbers, from the delivered file names.

    - A file is on a further track only when its partner without the suffix exists too
      ('Flute Take 3' + 'Flute Take 3_1': Musiversal's second track). 'Flute_1', 'Flute_2' alone
      are simply takes 1 and 2.
    - A file with "comp" in its name is a comp (any spelling: 'Comp A', 'flute_COMP_final').
    - Take numbers are the player's own: the last number in the name ('Flute Take 17' → 17), so
      gaps stay gaps and the last take recorded stays the last. Only when names carry no usable
      numbers (missing or repeated) does the file order decide, and 'numbered' is False.

    Returns [{'alt', 'comps': [Path], 'takes': [(number, Path)], 'numbered': bool}], plain set first."""
    stems = {f.stem.lower() for f in files}
    sets: dict[str, dict] = {}
    for f in files:
        m = ALT_SUFFIX.match(f.stem)
        alt, base = (m.group("alt"), m.group("base")) if m and m.group("base").lower() in stems else ("", f.stem)
        s = sets.setdefault(alt, {"alt": alt, "comps": [], "takes": [], "numbered": True})
        if COMP_WORD.search(base):
            s["comps"].append(f)
        else:
            nums = re.findall(r"\d+", base)
            s["takes"].append((int(nums[-1]) if nums else None, f))
    for s in sets.values():
        s["comps"].sort(key=lambda p: natural_key(p.name))
        numbers = [n for n, _ in s["takes"]]
        if None in numbers or len(set(numbers)) != len(numbers):
            ordered = sorted((f for _, f in s["takes"]), key=lambda p: natural_key(p.name))
            s["takes"], s["numbered"] = [(i + 1, f) for i, f in enumerate(ordered)], False
        else:
            s["takes"].sort(key=lambda t: t[0])
    return [sets[k] for k in sorted(sets, key=lambda a: (a != "", natural_key(a)))]


# ── WAV files ──────────────────────────────────────────────────────────────────

def wav_chunks(b: bytes) -> list[tuple[bytes, int, int]]:
    """(id, header offset, size) of each RIFF chunk. Raises for non-WAV and RF64."""
    if b[:4] == b"RF64":
        raise ValueError("RF64 (over 4 GB) isn't supported")
    if b[:4] != b"RIFF" or b[8:12] != b"WAVE":
        raise ValueError("not a WAV file")
    out, i = [], 12
    while i + 8 <= len(b):
        cid, size = b[i:i + 4], struct.unpack_from("<I", b, i + 4)[0]
        out.append((cid, i, size))
        i += 8 + size + (size & 1)
    return out


def wav_info(path: Path) -> dict:
    b = path.read_bytes()
    chunks = {c[0]: c for c in wav_chunks(b)}
    if b"fmt " not in chunks or b"data" not in chunks:
        raise ValueError(f"{path.name}: no fmt/data chunk")
    _, fo, _ = chunks[b"fmt "]
    _, ch, rate, _, _, bits = struct.unpack_from("<HHIIHH", b, fo + 8)
    _, do, dsize = chunks[b"data"]
    frames = dsize // (ch * bits // 8)
    tref = None
    if b"bext" in chunks:
        _, bo, bsize = chunks[b"bext"]
        if bsize >= BEXT_TIME_REFERENCE + 8:
            tref = struct.unpack_from("<Q", b, bo + 8 + BEXT_TIME_REFERENCE)[0]
    return {"frames": frames, "data_offset": do + 8, "channels": ch, "bits": bits, "rate": rate,
            "seconds": frames / rate if rate else 0.0, "time_reference": tref}


def stamp_time_reference(src: Path, dst: Path, samples: int) -> None:
    """Copy src to dst with the bext TimeReference set to `samples` (adding a bext chunk before
    the audio if there is none). The audio data is checked to be byte-identical afterwards."""
    b = bytearray(src.read_bytes())
    chunks = wav_chunks(bytes(b))
    data = next(c for c in chunks if c[0] == b"data")
    data_hash = hashlib.sha256(b[data[1] + 8:data[1] + 8 + data[2]]).digest()
    bext = next((c for c in chunks if c[0] == b"bext"), None)
    if bext and bext[2] >= BEXT_TIME_REFERENCE + 8:
        struct.pack_into("<Q", b, bext[1] + 8 + BEXT_TIME_REFERENCE, samples)
    else:
        if bext:  # too short to hold a TimeReference: replace it
            del b[bext[1]:bext[1] + 8 + bext[2] + (bext[2] & 1)]
        body = bytearray(BEXT_SIZE)
        body[256:256 + 9] = b"DS Monitor"[:9]          # Originator
        struct.pack_into("<Q", body, BEXT_TIME_REFERENCE, samples)
        struct.pack_into("<H", body, 346, 1)           # Version 1
        fmt = next(c for c in wav_chunks(bytes(b)) if c[0] == b"fmt ")
        at = fmt[1] + 8 + fmt[2] + (fmt[2] & 1)
        b[at:at] = b"bext" + struct.pack("<I", BEXT_SIZE) + body
        struct.pack_into("<I", b, 4, len(b) - 8)
    out = bytes(b)
    data = next(c for c in wav_chunks(out) if c[0] == b"data")
    if hashlib.sha256(out[data[1] + 8:data[1] + 8 + data[2]]).digest() != data_hash:
        raise RuntimeError(f"{src.name}: audio changed while stamping")
    dst.write_bytes(out)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


# ── Bar 1 ──────────────────────────────────────────────────────────────────────

def bar1_from_slim(xml_text: str, cue_number: str | None = None) -> str | None:
    """The bar-1 timecode of a cue export: the marker at tick 0 on its "Cue" track, named like
    '2m29 The Gift 02.48.01.19' → '02.48.01.19'. Works on slim exports (ds_track="Cue") and on
    plain Cubase exports, where a start marker named '<cue number> … <timecode>' is taken."""
    try:
        root = E.fromstring(xml_text)
    except E.ParseError:
        return None
    fallback = None
    for o in root.iter("obj"):
        if o.get("class") not in ("MRangeMarkerEvent", "MMarkerEvent"):
            continue
        vals = {c.get("name"): c.get("value") for c in o}
        try:
            if float(vals.get("Start") or -1) != 0:
                continue
        except ValueError:
            continue
        name = vals.get("Name") or ""
        m = TC_RE.search(name)
        if not m:
            continue
        track = (o.get("ds_track") or "").strip().lower()
        if track in ("cue", "cues"):
            return ".".join(m.groups())
        if not track and fallback is None:
            first = CUE_DIR.match(name.strip())
            if first and (cue_number is None or first.group("id").lower() == cue_number.lower()):
                fallback = ".".join(m.groups())
    return fallback


def tc_frames(tc: str, rate: str) -> int:
    hh, mm, ss, ff = (int(x) for x in re.split(r"[.:_]", tc))
    return ((hh * 60 + mm) * 60 + ss) * RATES[rate][0] + ff


def bar1_samples(tc: str, rate: str, sample_rate: int) -> int:
    """Samples since midnight at the timecode (BWF TimeReference). 01.01.57.22 at 23.976 / 48 kHz
    → 178,638,460 (2,002 samples per frame)."""
    v = Fraction(tc_frames(tc, rate)) * sample_rate / RATES[rate][1]
    if v.denominator != 1:
        raise ValueError(f"{tc} at {rate} fps isn't a whole number of samples at {sample_rate} Hz")
    return int(v)


def bar1_seconds(tc: str, rate: str) -> float:
    return float(Fraction(tc_frames(tc, rate)) / RATES[rate][1])


MAX_EXPORT_BYTES = 40 * 1024 * 1024  # plain exports bigger than this (full, unslimmed) are skipped


def _cue_exports(cue_dir: Path) -> list[Path]:
    """The cue's own XML exports, newest first (not takes archives, not huge full exports)."""
    out = []
    for p in cue_dir.rglob("*.xml"):
        if is_takes_path(p) or "auto saves" in [x.lower() for x in p.parts]:
            continue
        try:
            if p.stat().st_size <= MAX_EXPORT_BYTES:
                out.append(p)
        except OSError:
            pass
    return sorted(out, key=lambda p: p.stat().st_mtime, reverse=True)[:20]


def find_bar1(cue_dir: Path, cue_number: str | None = None) -> tuple[str | None, str | None]:
    """(timecode, where from) for a cue project folder: the start marker of its newest XML export,
    else the newest review mixdown's filename timecode ('… V1.1 01.01.57.22.wav')."""
    for p in _cue_exports(cue_dir):
        try:
            tc = bar1_from_slim(p.read_text(errors="replace"), cue_number)
        except OSError:
            continue
        if tc:
            return tc, p.name
    wavs = sorted((p for p in cue_dir.rglob("*.wav") if "mixdown" in [x.lower() for x in p.parts]
                   and not is_takes_path(p) and TC_RE.search(p.stem)),
                  key=lambda p: p.stat().st_mtime, reverse=True)
    if wavs:
        return ".".join(TC_RE.search(wavs[0].stem).groups()), wavs[0].name
    return None, None


def tempo_and_signature(cue_dir: Path) -> tuple[list, list]:
    """The project's MTempoEvent / MTimeSignatureEvent objects from the cue's newest XML export
    (audio files' own tempo maps are another class, xMTempoEvent), or ([], [])."""
    for p in _cue_exports(cue_dir):
        try:
            root = E.fromstring(p.read_text(errors="replace"))
        except (OSError, E.ParseError):
            continue
        tempo = [o for o in root.iter("obj") if o.get("class") == "MTempoEvent"]
        sig = [o for o in root.iter("obj") if o.get("class") == "MTimeSignatureEvent"]
        if tempo or sig:
            return tempo, sig
    return [], []


# ── Where the takes go ─────────────────────────────────────────────────────────

CUE_DIR = re.compile(r"^(?P<id>\d{1,3}m(?:\d{1,3}[a-z]?|[a-z]))[\s_-]+(?P<title>.+)$", re.I)


def project_dir(root: Path, folder_names: list[str]) -> Path:
    names = [n.strip().lower() for n in folder_names if n and n.strip()]
    hits = [p for p in root.iterdir() if p.is_dir() and p.name.lower() in names]
    if len(hits) != 1:
        raise LookupError(f"no unique project folder for {folder_names[0] if folder_names else '?'} in {root}")
    return hits[0]


def cue_dir(project: Path, cue_number: str, title: str) -> Path:
    """The cue's Cubase project folder (PROJECTS/<project>/Film Score/<cue>/ or one level less):
    one exact '<cue> <title>' match wins, else one folder with that cue number. Never guesses."""
    found = []
    for parent in [project] + [p for p in project.iterdir() if p.is_dir()]:
        for d in parent.iterdir():
            m = CUE_DIR.match(d.name) if d.is_dir() else None
            if m and m.group("id").lower() == cue_number.lower():
                found.append(d)
    want = f"{cue_number} {title}".strip().lower()
    exact = [d for d in found if d.name.strip().lower() == want]
    if len(exact) == 1:
        return exact[0]
    if len(found) == 1:
        return found[0]
    raise LookupError(f"no unique cue project folder for {cue_number}" + (f" ({len(found)} found)" if found else ""))


def theme_dir(project: Path, theme: str, preproduction: str | None = None) -> Path:
    """A theme's Cubase project: a folder named after the theme inside the project's
    pre-production folder."""
    pre = [p for p in project.iterdir() if p.is_dir() and (
        p.name.lower() == (preproduction or "").lower()
        or re.sub(r"[\s_-]", "", p.name.lower()).startswith("preprod"))]
    if len(pre) != 1:
        raise LookupError(f"no unique pre-production folder in {project.name}")
    hits = [d for d in pre[0].rglob("*") if d.is_dir() and d.name.strip().lower() == theme.strip().lower()
            and not is_takes_path(d)]
    if len(hits) != 1:
        raise LookupError(f'no unique folder "{theme}" in {pre[0].name}')
    return hits[0]


def new_dest(base: Path) -> Path:
    """base, or base (2), (3) … if it exists already. Never reuses an existing folder."""
    d, n = base, 2
    while d.exists():
        d = base.with_name(f"{base.name} ({n})")
        n += 1
    return d


# ── Position ───────────────────────────────────────────────────────────────────

def guide_lengths(folder: Path, before_day: str) -> list[float]:
    """Lengths of the WAV guides in the cue's Guides/ (and, for older cues, Scores/) folder. Guides
    saved before the end of the session day are preferred; if none is (copied or re-synced files
    lose their dates), all of them count."""
    cutoff = time.mktime(time.strptime(before_day, "%Y-%m-%d")) + 86400 if before_day else None
    before, every = [], []
    for sub in ("Guides", "Scores"):
        d = folder / sub
        if not d.is_dir():
            continue
        for p in d.iterdir():
            if p.suffix.lower() != ".wav" or JUNK.match(p.name):
                continue
            try:
                secs = wav_info(p)["seconds"]
            except Exception:
                continue
            every.append(secs)
            if cutoff is None or p.stat().st_mtime <= cutoff:
                before.append(secs)
    return before or every


def position_rule(info: dict, guides: list[float], bar1: int | None, tolerance=DEFAULT_TOLERANCE) -> str:
    """'length' (same length as a guide → from session start, bar 1), 'bwf' (stamped 0 or the
    cue's bar 1), else 'unknown' (still placed at bar 1, flagged)."""
    lo, hi = tolerance
    if any(lo <= info["seconds"] - g <= hi for g in guides):
        return "length"
    tref = info.get("time_reference")
    if tref is not None and (tref == 0 or (bar1 is not None and tref == bar1)):
        return "bwf"
    return "unknown"


# ── Track Archive ──────────────────────────────────────────────────────────────

def _child(e, tag, name):
    for c in e:
        if c.tag == tag and c.get("name") == name:
            return c
    raise KeyError(name)


def _remap_ids(subtree, next_id):
    """Give every object defined in subtree a fresh ID (and update references to it inside the
    subtree), so copies of the template's track/events don't collide. Returns the next free ID."""
    mapping = {}
    for e in subtree.iter():
        if e.get("ID") and e.get("class"):
            mapping[e.get("ID")] = str(next_id)
            next_id += 1
    for e in subtree.iter():
        if e.get("ID") in mapping:
            e.set("ID", mapping[e.get("ID")])
    return next_id


def build_archive(tracks: list[dict], project_start: float | None = None, tempo=(), signature=(),
                  template: Path = TEMPLATE) -> bytes:
    """A Cubase Track Archive (File › Import › Track Archive, Reference Media Files layout).

    tracks: [{'name', 'bus' (or None), 'play' (index of the event that plays, default 0),
              'events': [{'path', 'name', 'info' (wav_info)}]}].
    Each event goes on its own lane, in order, at tick 0 (bar 1). project_start: the cue's bar-1
    time in seconds since midnight (the import dialog's Project Start Time); tempo/signature:
    the cue's MTempoEvent/MTimeSignatureEvent objects, so bars match the cue project."""
    root = E.parse(template).getroot()
    next_id = max(int(e.get("ID")) for e in root.iter() if e.get("ID", "").isdigit()) + 1
    tlist = _child(root, "list", "track")
    proto_track = next(o for o in tlist if o.get("class") == "MAudioTrackEvent")
    for o in list(tlist):
        tlist.remove(o)

    routing = next(o for o in root if o.get("class") == "ExternalRouting")
    bus_list = _child(_child(routing, "member", "Audio"), "list", "Bus")
    out_items = [i for i in bus_list if any(c.get("name") == "Bus Type" and c.get("value") == "14" for c in i)]
    proto_bus = out_items[0]
    for i in out_items:
        bus_list.remove(i)
    used_uids = {int(c.get("value")) for i in bus_list for c in i if c.get("name") == "Bus UID"}
    bus_uid: dict[str, int] = {}

    for t in tracks:
        track = copy.deepcopy(proto_track)
        next_id = _remap_ids(track, next_id)
        node = _child(track, "obj", "Node")
        _child(node, "string", "Name").set("value", t["name"])
        for s in track.iter("string"):  # mixer channel name
            if s.get("name") == "String" and s.get("value") == "Flute Take 1":
                s.set("value", t["name"])
        domain = _child(node, "member", "Domain")
        if tempo:
            tl = next(l for l in domain.iter("list") if l.get("name") == "TempoEvent")
            for c in list(tl):
                tl.remove(c)
            for o in tempo:
                o = copy.deepcopy(o)
                o.attrib.pop("ds_track", None)
                tl.append(o)
            next_id = _remap_ids(tl, next_id)
        if signature:
            sl = next(l for l in domain.iter("list") if l.get("name") == "SignatureEvent")
            for c in list(sl):
                sl.remove(c)
            for o in signature:
                o = copy.deepcopy(o)
                o.attrib.pop("ds_track", None)
                sl.append(o)
            next_id = _remap_ids(sl, next_id)

        events = _child(node, "list", "Events")
        proto_ev = next(o for o in events if o.get("class") == "MAudioEvent")
        for o in list(events):
            events.remove(o)
        for lane, ev_spec in enumerate(t["events"]):
            info, path = ev_spec["info"], Path(ev_spec["path"])
            ev = copy.deepcopy(proto_ev)
            next_id = _remap_ids(ev, next_id)
            _child(ev, "float", "Start").set("value", "0")
            _child(ev, "float", "Length").set("value", str(info["frames"]))
            # Cubase plays the clip with the highest priority: the one marked to play (the comp, else
            # the latest take) gets it; the others follow in lane order.
            play, n = t.get("play", 0), len(t["events"])
            prio = n if lane == play else n - 1 - (lane if lane < play else lane - 1)
            _child(ev, "int", "Priority").set("value", str(prio))
            for c in [c for c in ev if c.get("name") == "Lane"]:
                ev.remove(c)
            if lane:
                ev.insert(list(ev).index(_child(ev, "int", "Priority")) + 1, E.Element("int", {"name": "Lane", "value": str(lane)}))
            _child(ev, "string", "Description").set("value", ev_spec["name"])
            clip = _child(ev, "obj", "AudioClip")
            _child(clip, "string", "Name").set("value", ev_spec["name"])
            hits = _child(clip, "list", "Events")
            for h in list(hits):
                hits.remove(h)
            fn = _child(clip, "obj", "Path")
            _child(fn, "string", "Name").set("value", path.name)
            _child(fn, "string", "Path").set("value", str(path.parent) + "/")
            af = next(o for o in clip.iter("obj") if o.get("class") == "AudioFile")
            # the AudioFile's FPath reference must point at this clip's own FNPath
            _child(af, "obj", "FPath").set("ID", fn.get("ID"))
            for name, value in (("FrameCount", info["frames"]), ("Sample Size", info["bits"]),
                                ("Frame Size", info["bits"] // 8 * info["channels"]),
                                ("Channels", info["channels"]), ("DataOffset", info["data_offset"])):
                _child(af, "int", name).set("value", str(value))
            _child(af, "float", "Rate").set("value", str(info["rate"]))
            for item in clip.iter("item"):
                for c in item:
                    if c.get("name") == "Stream":
                        c.set("ID", af.get("ID"))
                    if c.tag == "int" and c.get("name") == "Length":
                        c.set("value", str(info["frames"]))
            events.append(ev)

        out_value = next((m for m in track.iter("member") if m.get("name") == "OutputBusValue"), None)
        if t.get("bus"):
            if t["bus"] not in bus_uid:
                uid = max(used_uids | {999}) + 1  # Cubase matches the bus by name on import
                used_uids.add(uid)
                item = copy.deepcopy(proto_bus)
                _child(item, "string", "Name").set("value", t["bus"])
                _child(item, "int", "Bus UID").set("value", str(uid))
                bus_list.append(item)
                bus_uid[t["bus"]] = uid
            if out_value is not None:
                _child(out_value, "int", "Value").set("value", str(bus_uid[t["bus"]]))
        elif out_value is not None:
            parent = next(p for p in track.iter() if out_value in list(p))
            parent.remove(out_value)  # no known bus: Cubase's default output
        tlist.append(track)

    if project_start is not None:
        setup = next(o for o in root if o.get("class") == "PArrangeSetup")
        _child(_child(setup, "member", "Start"), "float", "Time").set("value", repr(float(project_start)))
    return b'<?xml version="1.0" encoding="utf-8"?>\n' + E.tostring(root, encoding="utf-8")


# ── Filing one delivery ────────────────────────────────────────────────────────

def bus_for(delivery: dict, buses: dict) -> str | None:
    """Output bus for a delivery: an exact name from "takes_buses", else the template family rule."""
    names = [k.strip().lower() for k in (delivery.get("instrument_key"), delivery.get("instrument")) if k and k.strip()]
    for k in names:
        if k in buses:
            return buses[k]
    for k in names:
        for pattern, bus in BUS_RULES:
            if re.search(pattern, k):
                return bus
    return None


def place_delivery(zip_path: Path, delivery: dict, watch_root: Path = WATCH_ROOT, cfg: dict | None = None) -> dict:
    """Extract, file, stamp and lay out one claimed delivery. Returns the /takes/update fields
    (status placed) or raises with a reason Dmitry can act on."""
    cfg = cfg if cfg is not None else config()
    tolerance = tuple(cfg.get("takes_length_tolerance") or DEFAULT_TOLERANCE)
    buses = {**DEFAULT_BUSES, **{k.lower(): v for k, v in (cfg.get("takes_buses") or {}).items()}}
    instrument = (delivery.get("instrument_key") or delivery.get("instrument") or "Takes").strip()
    player = (delivery.get("player") or "").strip()
    day = str(delivery.get("session_date") or "")[:10]

    proj = project_dir(watch_root, [delivery.get("cubase_folder_name") or "", delivery.get("project_title") or ""])
    if delivery.get("cue_number"):
        home = cue_dir(proj, delivery["cue_number"], delivery.get("cue_title") or "")
        prefix = delivery["cue_number"]
    elif delivery.get("theme_name"):
        home = theme_dir(proj, delivery["theme_name"], cfg.get("takes_preproduction_folder"))
        prefix = delivery["theme_name"]
    else:
        raise LookupError("the delivery has no cue or theme")

    staging = watch_root / STAGING_NAME / delivery["id"]
    if staging.exists():
        shutil.rmtree(staging)
    files = extract_audio(zip_path, staging)
    if not files:
        shutil.rmtree(staging, ignore_errors=True)
        raise ValueError("no audio files in the zip")

    rate = normalize_rate(delivery.get("frame_rate")) or DEFAULT_RATE
    tc, tc_source = find_bar1(home, delivery.get("cue_number"))
    warnings = []
    sets = group_takes(files)
    who = f" {player}" if player else ""   # /rec deliveries may name no player
    dest = new_dest(home / "Audio" / "Takes" / (f"{instrument} - {player} {day}" if player else f"{instrument} {day}").strip())
    (dest / "_original").mkdir(parents=True)

    guides = guide_lengths(home, day) if day else []
    records, archive_tracks, rules = [], [], []
    for n, s in enumerate(sets):
        # one take set: "Flute"; several: "Flute 1", "Flute 2" (Dmitry, 2026-11-30)
        num = f" {n + 1}" if len(sets) > 1 else ""
        tag = ""
        track = {"name": f"{instrument}{num} – {player}".strip(" –"), "bus": bus_for(delivery, buses), "events": []}
        names = []
        for i, f in enumerate(s["comps"]):
            names.append((f, f"{prefix} {instrument}{num}{who} Comp {chr(65 + i)}"))
        width = max(2, len(str(max([n for n, _ in s["takes"]], default=0))))
        for tn, f in s["takes"]:
            names.append((f, f"{prefix} {instrument}{num}{who} T{tn:0{width}d}"))
        if not s["numbered"] and s["takes"]:
            warnings.append(f"take numbers{num} come from the file order (the names don't number them) — check T01…")
        for src, name in names:
            original = dest / "_original" / src.name
            shutil.copy2(src, original)
            if original.stat().st_size != src.stat().st_size:
                raise IOError(f"{src.name}: copy size mismatch")
            work = dest / f"{name}{src.suffix.lower()}"
            info = wav_info(original) if src.suffix.lower() in (".wav", ".bwf") else None
            stamped = False
            if info:
                bar1 = bar1_samples(tc, rate, info["rate"]) if tc else None
                rule = position_rule(info, guides, bar1, tolerance)
                if bar1 is not None:
                    stamp_time_reference(original, work, bar1)
                    stamped = True
                else:
                    shutil.copy2(original, work)
                info = wav_info(work)
            else:
                rule = "unknown"
                shutil.copy2(original, work)
            rules.append(rule)
            records.append({"original": src.name, "file": work.name, "bytes": original.stat().st_size,
                            "sha256": sha256_file(original), "rule": rule, "stamped": stamped,
                            "seconds": round(info["seconds"], 3) if info else None,
                            "rate": info["rate"] if info else None})
            if info:
                ev_name = work.stem + (" (position unknown)" if rule == "unknown" else "")
                track["events"].append({"path": work, "name": ev_name, "info": info})
        if track["events"]:
            # plays by default: the comp if there is one (first lane), else the latest take (last lane)
            has_comp = bool(s["comps"]) and track["events"][0]["path"].stem.endswith(" Comp A")
            track["play"] = 0 if has_comp else len(track["events"]) - 1
            archive_tracks.append(track)

    shutil.rmtree(staging, ignore_errors=True)
    rates = {r["rate"] for r in records if r["rate"]}
    if rates - {48000}:
        warnings.append(f"sample rate {', '.join(str(r) for r in sorted(rates))} Hz, project is 48 kHz (Cubase offers to convert)")
    if not tc:
        warnings.append("bar 1 timecode not found in the cue's exports — files not stamped; check the archive's position")
    unknown = rules.count("unknown")
    if unknown:
        warnings.append(f"{unknown} take(s) don't match a guide's length: placed at bar 1, check them")
    if archive_tracks and not archive_tracks[0]["bus"]:
        warnings.append(f'no output bus known for "{instrument}" — add it to "takes_buses" in ~/.ds-monitor-config.json')

    archive = None
    if archive_tracks:
        tempo, sig = tempo_and_signature(home)
        archive = dest / f"{prefix} {instrument}{who} takes.xml"
        archive.write_bytes(build_archive(archive_tracks, bar1_seconds(tc, rate) if tc else None, tempo, sig))

    (dest / "delivery.json").write_text(json.dumps({
        "delivery_id": delivery["id"], "source": delivery.get("source"), "session_no": delivery.get("session_no"),
        "zip": zip_path.name, "instrument": delivery.get("instrument"), "player": player, "session_date": day,
        "bar1_timecode": tc, "bar1_from": tc_source, "frame_rate": rate, "files": records,
    }, indent=2))

    counts = [len(s["takes"]) for s in sets]
    summary = f"{counts[0]} takes" + "".join(f" + {c} on a {'second' if i == 1 else 'further'} track" for i, c in enumerate(counts[1:], 1))
    summary += " · all at bar 1" if not unknown else f" · {unknown} position unknown"
    rel = lambda p: str(p.relative_to(watch_root)) if p else None
    return {"status": "placed", "take_count": len(records), "dest_path": rel(dest), "archive_path": rel(archive),
            "position_summary": {r["file"]: r["rule"] for r in records}, "summary": summary, "warnings": warnings}


# ── Worker and the inbox loop ──────────────────────────────────────────────────

class Worker:
    def __init__(self, secret: str | None = None, base: str = WORKER_URL):
        self.secret = secret if secret is not None else os.environ.get("DS_MONITOR_SECRET", "").strip()
        self.base = base

    def _call(self, route: str, body: dict | None = None):
        import urllib.request
        req = urllib.request.Request(self.base + route, method="POST" if body is not None else "GET",
                                     data=json.dumps(body).encode() if body is not None else None,
                                     headers={"Authorization": f"Bearer {self.secret}", "Content-Type": "application/json",
                                              "User-Agent": "ds-monitor"})
        with urllib.request.urlopen(req, timeout=20) as r:
            return json.loads(r.read() or b"{}")

    def waiting(self): return self._call("waiting").get("deliveries", [])
    def claim(self, id_, session_no=None): return self._call("claim", {"id": id_, "session_no": session_no})
    def update(self, **fields): return self._call("update", fields)


class TakeImporter:
    def __init__(self, log, send_telegram=None, worker: Worker | None = None, inbox: Path | None = None,
                 watch_root: Path = WATCH_ROOT, now=time.time, downloads=None):
        cfg = config()
        self.log, self.send_telegram = log, send_telegram or (lambda text: False)
        self.worker = worker or Worker()
        self.inbox = inbox or Path(os.path.expanduser(cfg.get("takes_inbox") or str(DEFAULT_INBOX)))
        # Musiversal zips are also picked up straight from Downloads ("takes_downloads": a path, or false)
        dl = cfg.get("takes_downloads", str(DEFAULT_DOWNLOADS)) if downloads is None else downloads
        self.downloads = Path(os.path.expanduser(dl)) if dl else None
        self.downloads_denied = False
        self.watch_root, self.now = watch_root, now
        self.sizes: dict[Path, tuple] = {}
        self.unmatched: dict[Path, float] = {}

    def _settled(self, p: Path) -> bool:
        if p.is_dir():  # a folder: every file in it unchanged
            files = [f for f in p.rglob("*") if f.is_file()]
            stats = [f.stat() for f in files]
            sig = (len(files), sum(x.st_size for x in stats), max([x.st_mtime for x in stats], default=0))
            newest = sig[2]
        else:
            st = p.stat()
            sig, newest = (st.st_size, st.st_mtime), st.st_mtime
        prev, self.sizes[p] = self.sizes.get(p), sig
        return prev == sig and sig[0] > 0 and self.now() - newest >= SETTLE_SECONDS

    def _move(self, p: Path, sub: str):
        target = new_dest(self.inbox / sub / p.name)
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.move(str(p), str(target))
        self.sizes.pop(p, None)
        self.unmatched.pop(p, None)

    def _process(self, z: Path, d: dict) -> None:
        """Claim the delivery, file the takes, report back; the zip/folder moves to Takes Inbox/_done."""
        claim = self.worker.claim(d["id"], (parse_zip_name(z.name if z.suffix.lower() == ".zip" else z.name + ".zip") or {}).get("session_no"))
        if not claim.get("claimed"):
            return
        self.log(f"[takes] {z.name} → {d.get('cue_number') or d.get('theme_name')} ({d['instrument']}, {d.get('player') or '?'})")
        try:
            session_no = (claim.get("delivery") or {}).get("session_no")
            result = place_delivery(z, {**d, "session_no": session_no}, self.watch_root)
            self.worker.update(id=d["id"], **result)
            self._move(z, "_done")
            self.log(f"[takes] placed: {result['dest_path']} ({result['summary']})")
        except Exception as e:
            self.log(f"[takes] {z.name} not placed: {e}")
            self.worker.update(id=d["id"], status="failed", status_message=str(e)[:300])
            self._move(z, "_failed")

    def _downloads_items(self) -> list[Path]:
        """Musiversal downloads in ~/Downloads: zips named like a delivery, or the folder Safari
        leaves when it unzips one. Nothing else there is ever looked at."""
        if not self.downloads:
            return []
        try:
            entries = list(self.downloads.iterdir())
        except PermissionError:
            if not self.downloads_denied:
                self.downloads_denied = True
                self.log(f"[takes] no permission to read {self.downloads}")
                self.send_telegram("🎻 DS Monitor can't read your Downloads folder, so Musiversal zips there aren't picked up. "
                                   "Allow it in System Settings › Privacy & Security › Files and Folders (python3 → Downloads), "
                                   "or drop the zips into Takes Inbox.")
            return []
        except FileNotFoundError:
            return []
        self.downloads_denied = False
        return [p for p in entries if not p.name.startswith(".") and (
            (p.is_file() and MUSIVERSAL_ZIP.match(p.name)) or (p.is_dir() and MUSIVERSAL_ZIP.match(p.name + ".zip")))]

    def tick(self):
        if not self.worker.secret:
            return
        # Takes Inbox: zips and folders; _done/_failed and hidden entries are ours or the system's
        inbox = []
        if self.inbox.is_dir():
            inbox = [p for p in self.inbox.iterdir() if not p.name.startswith((".", "_"))
                     and ((p.is_file() and p.suffix.lower() == ".zip") or p.is_dir())]
        downloads = self._downloads_items()
        ready_inbox = [p for p in inbox if self._settled(p)]
        ready_dl = [p for p in downloads if self._settled(p)]
        if not ready_inbox and not ready_dl:
            return
        deliveries = self.worker.waiting()
        for z in ready_inbox:
            found = match_deliveries(z.name, deliveries) or match_manual(z.name, deliveries)
            if len(found) != 1:
                first = self.unmatched.setdefault(z, self.now())
                if self.now() - first >= NO_MATCH_GIVE_UP and first > 0:
                    what = "more than one delivery fits" if found else "no waiting delivery fits"
                    self.send_telegram(f"🎻 Takes Inbox: {z.name} — {what}. Leaving it there.")
                    self.unmatched[z] = -1.0  # told once
                continue
            self._process(z, found[0])
        # Downloads: only a zip/folder that matches exactly one waiting Musiversal delivery; silent otherwise
        for z in ready_dl:
            found = match_deliveries(z.name if z.suffix.lower() == ".zip" else z.name + ".zip", deliveries)
            if len(found) == 1:
                self._process(z, found[0])

    def run_forever(self, interval: float = 60):
        while True:
            try:
                self.tick()
            except Exception as e:
                self.log(f"[takes] inbox check failed: {e}")
            time.sleep(interval)
