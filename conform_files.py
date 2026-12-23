"""Re-stamp a cue's stems for a new picture cut: copies only, changed in place, then checked.

A copy starts as Cubase's own file, byte for byte. Only the characters that hold the start
time are overwritten:

    bext   TimeReference                                  (8 bytes)
    iXML   BWF_TIME_REFERENCE_HIGH / _LOW                 (the same number as text)
    iXML   STEINBERG MediaStartTime                       (the same start in seconds)

plus the timecode in the filename. The file size, the chunk order and every chunk size stay the
same. When the new seconds need more or fewer characters than the old ones, the difference is
taken from (or added to) the tabs that indent that one line, which XML ignores.

Anything this module doesn't fully recognise is refused with a reason (`Refused`), never
repaired: no stamp, RF64/BW64, two time stamps that disagree, an old time left somewhere else.

Frame maths uses exact fractions: at 48 kHz and 23.976 one frame is exactly 2,002 samples.
"""

from __future__ import annotations

import hashlib
import os
import re
import shutil
import struct
import subprocess
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import bwf_check
from bwf_check import RATES, TC_RE

BLOCK = 1 << 20
SAMPLE_RATE, BITS = 48000, 24            # the agreed delivery format
MAX_TEXT_CHUNK = 1 << 20                 # bext/iXML/other non-audio chunks are read whole
CUE_PREFIX = re.compile(r"^(\d{1,3}m(?:\d{1,3}[a-z]?|[a-z]))(?=[\s_-])", re.I)
VERSION = re.compile(r"\sV(\d+(?:\.\d+)*)\s*$", re.I)
CONFLICT = re.compile(r"conflicted copy|\(\d+\)$|\bcopy( \d+)?$|-\d{2}$", re.I)
MIX_STEM = "00_2MIX"
UNFINISHED = "UNFINISHED - do not use"


class Refused(Exception):
    """This file or cue can't be re-stamped safely; the message says why."""


# ── Timecode ───────────────────────────────────────────────────────────────

def parse_tc(text: str, rate: str) -> int:
    """'01:01:57:22' (or with dots) → frames since midnight. Strict: ff must exist at this rate."""
    m = re.fullmatch(r"(\d{2})[:.](\d{2})[:.](\d{2})[:.](\d{2})", str(text).strip())
    if not m:
        raise ValueError(f"not a timecode: {text!r}")
    hh, mm, ss, ff = map(int, m.groups())
    nominal = RATES[rate][0]
    if hh > 23 or mm > 59 or ss > 59 or ff >= nominal:
        raise ValueError(f"not a timecode at {rate} fps: {text!r}")
    return ((hh * 60 + mm) * 60 + ss) * nominal + ff


def format_tc(frames: int, rate: str, sep: str = ":") -> str:
    nominal = RATES[rate][0]
    if not 0 <= frames < 24 * 3600 * nominal:
        raise ValueError("timecode outside 00:00:00:00–23:59:59")
    return bwf_check.tc_string(frames, nominal).replace(":", sep)


def frames_to_samples(frames: int, rate: str, sample_rate: int = SAMPLE_RATE) -> int:
    samples = frames * Fraction(sample_rate) / RATES[rate][1]
    if samples.denominator != 1:
        raise ValueError(f"{sample_rate} Hz at {rate} fps doesn't give whole-sample frames")
    return int(samples)


def seconds_text(samples: int, sample_rate: int = SAMPLE_RATE) -> str:
    """The way Cubase 15 writes MediaStartTime: up to six decimals, no trailing zeros."""
    micro = round(Fraction(samples, sample_rate) * 1_000_000)
    whole, part = divmod(micro, 1_000_000)
    return f"{whole}.{part:06d}".rstrip("0").rstrip(".")


# ── Reading a WAV ──────────────────────────────────────────────────────────

@dataclass
class Chunk:
    id: bytes
    offset: int      # of the 8-byte chunk header
    size: int        # as written in the header

    @property
    def body(self) -> int:
        return self.offset + 8


def read_chunks(f, file_size: int) -> list[Chunk]:
    """Every chunk, refusing anything where the chunks don't fill the file exactly."""
    f.seek(0)
    head = f.read(12)
    if len(head) < 12 or head[8:12] != b"WAVE":
        raise Refused("not a WAV file")
    if head[:4] != b"RIFF":
        raise Refused(f"{head[:4].decode('latin-1')} file (the large-file kind of WAV): "
                      "not handled, export it again as a normal WAV")
    if struct.unpack("<I", head[4:8])[0] + 8 != file_size:
        raise Refused("the size in the header doesn't match the file (unfinished export or extra data)")
    chunks, pos = [], 12
    while pos < file_size:
        f.seek(pos)
        header = f.read(8)
        if len(header) < 8:
            raise Refused("extra bytes after the last chunk")
        cid, size = struct.unpack("<4sI", header)
        end = pos + 8 + size + (size & 1)
        if end > file_size:
            raise Refused(f"the {cid.decode('latin-1').strip()} chunk runs past the end of the file")
        chunks.append(Chunk(cid, pos, size))
        pos = end
    for cid in (b"fmt ", b"data", b"bext", b"iXML"):
        if sum(c.id == cid for c in chunks) > 1:
            raise Refused(f"two {cid.decode().strip()} chunks")
    return chunks


@dataclass
class Edit:
    offset: int      # in the file
    old: bytes
    new: bytes       # always the same length as old
    what: str


@dataclass
class WavPlan:
    path: Path
    size: int
    mtime_ns: int
    audio_offset: int
    audio_size: int
    channels: int
    frames: int              # length in samples
    old_samples: int
    has_ixml: bool
    chunks: list[tuple[str, int, int]]


def _field(xml: bytes, tag: bytes) -> re.Match | None:
    found = list(re.finditer(rb"([ \t]*)<" + tag + rb">([^<]*)</" + tag + rb">", xml))
    if len(found) > 1:
        raise Refused(f"iXML has {tag.decode()} twice")
    return found[0] if found else None


def _media_start(xml: bytes) -> re.Match | None:
    """The VALUE line of the STEINBERG attribute named MediaStartTime."""
    found = []
    for attr in re.finditer(rb"<ATTR>.*?</ATTR>", xml, re.S):
        if re.search(rb"<NAME>\s*MediaStartTime\s*</NAME>", attr.group()):
            values = [m for m in re.finditer(rb"([ \t]*)<VALUE>([^<]*)</VALUE>", xml[:attr.end()])
                      if m.start() >= attr.start()]
            if len(values) != 1:
                raise Refused("iXML MediaStartTime can't be read")
            found.append(values[0])
    if len(found) > 1:
        raise Refused("iXML has MediaStartTime twice")
    return found[0] if found else None


def _same_length(m: re.Match, tag: bytes, value: bytes) -> bytes:
    """The line with a new value and exactly the old length, the indentation taking the difference."""
    indent, spare = m.group(1), len(m.group(2)) - len(value)
    if spare > 0:
        indent += (indent[-1:] or b" ") * spare
    elif spare < 0:
        if len(indent) < -spare:
            raise Refused(f"no room for the new {tag.decode()} without changing the file's size")
        indent = indent[:spare]
    out = indent + b"<" + tag + b">" + value + b"</" + tag + b">"
    assert len(out) == len(m.group())
    return out


# (tag, how the value follows from the stamp in samples)
IXML_FIELDS = (
    (b"BWF_TIME_REFERENCE_HIGH", lambda s, sr: str(s >> 32)),
    (b"BWF_TIME_REFERENCE_LOW", lambda s, sr: str(s & 0xFFFFFFFF)),
    (b"TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_HI", lambda s, sr: str(s >> 32)),
    (b"TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_LO", lambda s, sr: str(s & 0xFFFFFFFF)),
)


def ixml_edits(xml: bytes, old: int, new: int, sr: int = SAMPLE_RATE) -> list[tuple[int, bytes, bytes, str]]:
    """[(offset, old bytes, new bytes, name)] for every iXML field that carries the start time."""
    edits = []
    for tag, value in IXML_FIELDS:
        m = _field(xml, tag)
        if m is None:
            continue
        if m.group(2).decode("latin-1").strip() != value(old, sr):
            raise Refused(f"iXML {tag.decode()} is {m.group(2).decode('latin-1')}, "
                          f"but the broadcast stamp says {value(old, sr)}")
        edits.append((m.start(), m.group(), _same_length(m, tag, value(new, sr).encode()), tag.decode()))
    names = {e[3] for e in edits}
    for hi, lo in (("BWF_TIME_REFERENCE_HIGH", "BWF_TIME_REFERENCE_LOW"),
                   ("TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_HI", "TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_LO")):
        if (hi in names) != (lo in names):
            raise Refused(f"iXML has only one of {hi} and {lo}")
    if "BWF_TIME_REFERENCE_LOW" not in names:
        raise Refused("iXML has no BWF_TIME_REFERENCE (not the agreed Cubase export settings)")
    m = _media_start(xml)
    if m is None:
        raise Refused("iXML has no MediaStartTime (not the agreed Cubase export settings)")
    if m.group(2).decode("latin-1").strip() != seconds_text(old, sr):
        raise Refused(f"iXML MediaStartTime is {m.group(2).decode('latin-1')}, "
                      f"but the broadcast stamp says {seconds_text(old, sr)}")
    edits.append((m.start(), m.group(), _same_length(m, b"VALUE", seconds_text(new, sr).encode()),
                  "MediaStartTime"))
    return edits


def _leftovers(blob: bytes, old_samples: int, rate: str) -> str | None:
    """An old start time still written somewhere in a non-audio chunk, or None."""
    frames = int(Fraction(old_samples, SAMPLE_RATE) * RATES[rate][1])
    parts = format_tc(frames, rate).split(":")
    if re.search(rb"(?<!\d)" + rb"[:.;_]".join(p.encode() for p in parts) + rb"(?!\d)", blob):
        return "timecode " + ":".join(parts)
    if old_samples and re.search(rb"(?<![\d.])" + str(old_samples).encode() + rb"(?![\d.])", blob):
        return f"sample position {old_samples}"
    seconds = seconds_text(old_samples)
    if "." in seconds and re.search(rb"(?<![\d.])" + re.escape(seconds.encode()) + rb"(?!\d)", blob):
        return f"start time {seconds} s"
    if old_samples > 0xFFFF and struct.pack("<I", old_samples & 0xFFFFFFFF) in blob:
        return "a binary copy of the old sample position"
    return None


def inspect_wav(path: Path, old_frames: int, rate: str) -> WavPlan:
    """Check that a file is one we know how to re-stamp, starting at old_frames. Refused if not."""
    if path.is_symlink() or not path.is_file():
        raise Refused("not a normal file")
    stat = path.stat()
    with open(path, "rb") as f:
        chunks = read_chunks(f, stat.st_size)
        by_id = {c.id: c for c in chunks}
        if b"fmt " not in by_id or b"data" not in by_id:
            raise Refused("no audio in the file")
        f.seek(by_id[b"fmt "].body)
        fmt = f.read(by_id[b"fmt "].size)
        if len(fmt) < 16:
            raise Refused("unreadable format chunk")
        tag, channels, sr, _, align, bits = struct.unpack_from("<HHIIHH", fmt)
        if tag == bwf_check.WAVE_FORMAT_EXTENSIBLE and len(fmt) >= 26:
            tag = struct.unpack_from("<H", fmt, 24)[0]
        if (tag, sr, bits) != (bwf_check.WAVE_FORMAT_PCM, SAMPLE_RATE, BITS):
            raise Refused(f"{sr} Hz / {bits}-bit{'' if tag == 1 else ' (not plain PCM)'}, "
                          "not the agreed 48 kHz / 24-bit WAV")
        data = by_id[b"data"]
        if not channels or align != channels * bits // 8 or not data.size or data.size % align:
            raise Refused("the audio length isn't a whole number of samples")
        if b"bext" not in by_id:
            raise Refused("no broadcast stamp in the file; export it again from Cubase with "
                          "Insert Broadcast Wave Chunk on")
        others = {}
        for c in chunks:
            if c.id != b"data":
                if c.size > MAX_TEXT_CHUNK:
                    raise Refused(f"unexpectedly large {c.id.decode('latin-1').strip()} chunk")
                f.seek(c.offset)
                others[c.offset] = (c, f.read(8 + c.size))
    old_samples = frames_to_samples(old_frames, rate)
    bext = others[by_id[b"bext"].offset][1][8:]
    if len(bext) < 602:
        raise Refused("the broadcast chunk is too short")
    stamp = struct.unpack_from("<Q", bext, bwf_check.BEXT_TIME_REFERENCE)[0]
    if stamp != old_samples:
        at = Fraction(stamp, SAMPLE_RATE) * RATES[rate][1]
        reads = format_tc(int(at), rate) if at < 24 * 3600 * RATES[rate][0] else "past midnight"
        raise Refused(f"the broadcast stamp reads {reads}{'' if at.denominator == 1 else ' plus part of a frame'}, "
                      f"not {format_tc(old_frames, rate)}")
    has_ixml = b"iXML" in by_id
    if not has_ixml:
        raise Refused("no iXML in the file; export it again from Cubase with Insert iXML Chunk on")
    xml = others[by_id[b"iXML"].offset][1][8:]
    ixml_rate, raw, drop = bwf_check.ixml_timecode(xml.decode("utf-8", "replace"))
    drop_attr = re.search(rb"<NAME>MediaDropFrames</NAME>.*?<VALUE>([^<]*)</VALUE>", xml, re.S)
    if drop or (drop_attr and drop_attr.group(1).strip() != b"0"):
        raise Refused("drop-frame timecode")
    if ixml_rate != rate:
        raise Refused(f"exported at {raw or 'an unknown frame rate'}, but the project is {rate} fps")
    # Dry run with a different time: it must be possible, and leave no trace of the old one.
    trial = old_samples + 2 * frames_to_samples(1, rate)
    blobs = {off: bytearray(b) for off, (c, b) in others.items()}
    for e in _edits(others, by_id, old_samples, trial):
        c = max((c for c in by_id.values() if c.offset <= e.offset and c.id != b"data"),
                key=lambda c: c.offset)
        blobs[c.offset][e.offset - c.offset:e.offset - c.offset + len(e.old)] = e.new
    for off, blob in blobs.items():
        left = _leftovers(bytes(blob), old_samples, rate)
        if left:
            raise Refused(f"the {others[off][0].id.decode('latin-1').strip()} chunk also holds the old "
                          f"{left} in a place this tool doesn't know")
    return WavPlan(path, stat.st_size, stat.st_mtime_ns, data.body, data.size, channels,
                   data.size // align, old_samples, has_ixml,
                   [(c.id.decode("latin-1"), c.offset, c.size) for c in chunks])


def _edits(others, by_id, old: int, new: int) -> list[Edit]:
    at = by_id[b"bext"].body + bwf_check.BEXT_TIME_REFERENCE
    edits = [Edit(at, struct.pack("<Q", old), struct.pack("<Q", new), "bext TimeReference")]
    ixml = by_id[b"iXML"]
    for off, was, now, name in ixml_edits(others[ixml.offset][1][8:], old, new):
        edits.append(Edit(ixml.body + off, was, now, "iXML " + name))
    return edits


def plan_edits(path: Path, old_samples: int, new_samples: int) -> list[Edit]:
    with open(path, "rb") as f:
        chunks = read_chunks(f, path.stat().st_size)
        others = {}
        for c in chunks:
            if c.id != b"data":
                f.seek(c.offset)
                others[c.offset] = (c, f.read(8 + c.size))
    return _edits(others, {c.id: c for c in chunks}, old_samples, new_samples)


# ── Hashes ─────────────────────────────────────────────────────────────────

def sha256(path: Path, start: int = 0, length: int | None = None) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        f.seek(start)
        left = length
        while left is None or left > 0:
            block = f.read(BLOCK if left is None else min(BLOCK, left))
            if not block:
                break
            h.update(block)
            if left is not None:
                left -= len(block)
    return h.hexdigest()


# ── Copying and checking ───────────────────────────────────────────────────

def _copy_new(src: Path, dst: Path) -> str:
    """Copy to a file that must not exist yet; returns the sha256 of what was read."""
    h = hashlib.sha256()
    fd = os.open(dst, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644)
    with os.fdopen(fd, "wb") as out, open(src, "rb") as f:
        while block := f.read(BLOCK):
            h.update(block)
            out.write(block)
        out.flush()
        os.fsync(out.fileno())
    return h.hexdigest()


def write_copy(src: Path, dst: Path, old_samples: int, new_samples: int, expect_sha: str) -> list[Edit]:
    """A byte-for-byte copy of src at dst, with only the time fields overwritten."""
    if _copy_new(src, dst) != expect_sha:
        raise Refused("the original changed since it was approved")
    edits = plan_edits(dst, old_samples, new_samples)
    with open(dst, "r+b") as f:
        for e in edits:
            assert len(e.old) == len(e.new)
            f.seek(e.offset)
            if f.read(len(e.old)) != e.old:
                raise Refused(f"{e.what} moved while copying")
            f.seek(e.offset)
            f.write(e.new)
        f.flush()
        os.fsync(f.fileno())
    return edits


def differing_ranges(a: Path, b: Path) -> list[tuple[int, int]]:
    """[(start, end)] of the bytes that differ. The files must be the same size."""
    if a.stat().st_size != b.stat().st_size:
        raise Refused("the copy isn't the same size as the original")
    out: list[tuple[int, int]] = []
    pos = 0
    with open(a, "rb") as fa, open(b, "rb") as fb:
        while True:
            x, y = fa.read(BLOCK), fb.read(BLOCK)
            if not x and not y:
                return out
            if x != y:
                for i, (p, q) in enumerate(zip(x, y)):
                    if p != q:
                        at = pos + i
                        if out and out[-1][1] == at:
                            out[-1] = (out[-1][0], at + 1)
                        else:
                            out.append((at, at + 1))
            pos += len(x)


def _xml_line(xml: bytes, body: int, tag: bytes, after: int, what: str) -> list[tuple[int, int, str]]:
    """One element with the indentation in front of it, as a range in the file."""
    opening = xml.find(b"<" + tag + b">", after)
    if opening < 0:
        return []
    closing = xml.find(b"</" + tag + b">", opening) + len(tag) + 3
    return [(body + xml.rfind(b">", 0, opening) + 1, body + closing, what)]


def allowed_ranges(src: Path) -> list[tuple[int, int, str]]:
    """Where the copy may differ, found again from the original without the writer's edit list."""
    raw_chunks = {}
    with open(src, "rb") as f:
        for c in read_chunks(f, src.stat().st_size):
            if c.id in (b"bext", b"iXML"):
                f.seek(c.body)
                raw_chunks[c.id] = (c.body, f.read(c.size))
    body, _ = raw_chunks[b"bext"]
    out = [(body + 338, body + 346, "bext TimeReference")]
    body, xml = raw_chunks[b"iXML"]
    for name in ("BWF_TIME_REFERENCE_HIGH", "BWF_TIME_REFERENCE_LOW",
                 "TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_HI", "TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_LO"):
        out += _xml_line(xml, body, name.encode(), 0, name)
    out += _xml_line(xml, body, b"VALUE", xml.find(b"MediaStartTime"), "MediaStartTime")
    return out


def ffmpeg_reads(ffmpeg: str, path: Path) -> tuple[str | None, str]:
    """(time_reference, md5 of the decoded audio) as ffmpeg reads the file."""
    def run(*args):
        done = subprocess.run([ffmpeg, "-v", "error", "-xerror", "-i", str(path), *args, "-"],
                              capture_output=True, stdin=subprocess.DEVNULL)
        if done.returncode or done.stderr.strip():
            raise Refused("ffmpeg can't read the file: " + done.stderr.decode("utf-8", "replace")[-200:].strip())
        return done.stdout
    ref = re.search(rb"^time_reference=(\d+)", run("-f", "ffmetadata"), re.M)
    md5 = re.search(rb"MD5=([0-9a-f]{32})", run("-map", "0:a:0", "-c:a", "pcm_s24le", "-f", "md5"))
    if not md5:
        raise Refused("ffmpeg couldn't decode the file")
    return (ref.group(1).decode() if ref else None), md5.group(1).decode()


def afinfo_problem(src: Path, dst: Path) -> str | None:
    """macOS's own audio reader (Core Audio) must describe both files the same way."""
    tool = "/usr/bin/afinfo"
    if not os.path.exists(tool):
        return None
    answers = []
    for p in (src, dst):
        run = subprocess.run([tool, str(p)], capture_output=True, text=True, stdin=subprocess.DEVNULL)
        if run.returncode:
            return f"macOS can't open {'the copy' if p is dst else 'the original'}"
        keep = ("Data format", "audio bytes", "audio packets", "audio data file offset", "estimated duration")
        answers.append([l for l in run.stdout.splitlines() if l.strip().startswith(keep)])
    return None if answers[0] == answers[1] else "macOS reads the copy differently from the original"


def verify_copy(src: Path, dst: Path, new_frames: int, rate: str, expect_sha: str,
                audio: tuple[int, int], ffmpeg: str | None = None) -> list[str]:
    """Reopen the finished copy and check it against the original. Returns the problems found."""
    problems = []
    old_tc = TC_RE.search(src.stem)
    new_tc = TC_RE.search(dst.stem)
    want = format_tc(new_frames, rate, ".")
    if not old_tc or not new_tc or new_tc.group() != want:
        problems.append(f"the filename doesn't read {want}")
    elif src.name[:old_tc.start()] + want + src.name[old_tc.end():] != dst.name:
        problems.append("more than the timecode changed in the filename")
    if sha256(src) != expect_sha:
        problems.append("the original changed since it was approved")
    try:
        allowed = allowed_ranges(src)
        for start, end in differing_ranges(src, dst):
            if not any(a <= start and end <= b for a, b, _ in allowed):
                problems.append(f"bytes {start}–{end} differ outside the time fields")
                break
    except Refused as e:
        return problems + [str(e)]
    if sha256(src, *audio) != sha256(dst, *audio):
        problems.append("the audio isn't identical")
    # Read the copy the way DS Monitor's mixdown check does, sharing no code with the writer.
    info = bwf_check.parse_wav(dst.read_bytes())
    stamp = bwf_check.check_stamp(dst.name, info, rate)
    if stamp.status != "PASS":
        problems.append("stamp check: " + (stamp.summary or stamp.detail))
    problems += ixml_problems(info, rate)
    if other_ixml(info.ixml) != other_ixml(bwf_check.parse_wav(src.read_bytes()).ixml):
        problems.append("something other than the start time changed in the iXML")
    if ffmpeg:
        try:
            ref, audio_md5 = ffmpeg_reads(ffmpeg, dst)
            if ref != str(info.time_reference):
                problems.append(f"ffmpeg reads the stamp as {ref}")
            if audio_md5 != ffmpeg_reads(ffmpeg, src)[1]:
                problems.append("ffmpeg decodes different audio")
        except Refused as e:
            problems.append(str(e))
    apple = afinfo_problem(src, dst)
    if apple:
        problems.append(apple)
    return problems


def ixml_problems(info, rate: str) -> list[str]:
    """Parse the iXML as XML and compare every start time in it with the broadcast stamp."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring((info.ixml or "").strip(" \0\r\n"))
    except ET.ParseError as e:
        return [f"iXML isn't valid XML ({e})"]
    out, stamp = [], info.time_reference
    for hi, lo in (("BWF_TIME_REFERENCE_HIGH", "BWF_TIME_REFERENCE_LOW"),
                   ("TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_HI", "TIMESTAMP_SAMPLES_SINCE_MIDNIGHT_LO")):
        h, l = root.findtext(f".//{hi}"), root.findtext(f".//{lo}")
        if h is not None and l is not None and (int(h) << 32) + int(l) != stamp:
            out.append(f"iXML {lo} doesn't match the broadcast stamp")
    start = [a.findtext("VALUE") for a in root.iter("ATTR") if a.findtext("NAME") == "MediaStartTime"]
    if len(start) != 1 or round(Fraction(start[0]) * info.sample_rate) != stamp:
        out.append("iXML MediaStartTime doesn't match the broadcast stamp")
    if bwf_check.ixml_frame_rate(info.ixml) != rate:
        out.append("iXML frame rate changed")
    return out


def other_ixml(text: str | None) -> list | None:
    """Everything the iXML says except the start time, for comparing copy and original."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring((text or "").strip(" \0\r\n"))
    except ET.ParseError:
        return None
    skip = {tag.decode() for tag, _ in IXML_FIELDS}
    out = []

    def walk(node, path):
        start = node.tag == "ATTR" and node.findtext("NAME") == "MediaStartTime"
        out.append((path, sorted(node.attrib.items()),
                    None if node.tag in skip else (node.text or "").strip()))
        for child in node:
            if not (start and child.tag == "VALUE"):
                walk(child, f"{path}/{child.tag}")
    walk(root, root.tag)
    return out


# ── A cue's files ──────────────────────────────────────────────────────────

@dataclass
class FileItem:
    path: Path
    kind: str                    # "wav" or "midi"
    part: str                    # stem name: what follows the timecode ("00_2MIX", "Piano DRY")
    size: int
    sha: str = ""
    wav: WavPlan | None = None


@dataclass
class CueFiles:
    folder: Path
    files: list[FileItem] = field(default_factory=list)
    problems: list[str] = field(default_factory=list)      # any one of these holds the whole cue
    skipped: list[tuple[str, str]] = field(default_factory=list)

    @property
    def stems(self) -> list[FileItem]:
        return [f for f in self.files if f.kind == "wav"]


def midi_time_offset(data: bytes) -> bool:
    """Does a MIDI file carry a non-zero SMPTE offset (meta event FF 54 05)?"""
    at = data.find(b"\xff\x54\x05")
    while at >= 0:
        event = data[at + 3:at + 8]
        if (event[0] & 0x1F, *event[1:]) != (0, 0, 0, 0, 0):
            return True
        at = data.find(b"\xff\x54\x05", at + 1)
    return False


def scan_cue(folder: Path, cue_number: str, old_frames: int, rate: str) -> CueFiles:
    """Read a cue's stems folder. Every visible file is either in `files` or named in `problems`."""
    cue = CueFiles(folder)
    names: dict[str, str] = {}
    prefixes = set()
    for path in sorted(folder.iterdir(), key=lambda p: p.name.casefold()):
        if path.name.startswith(".") or path.name == "Icon\r":
            continue
        if path.is_dir():
            cue.problems.append(f"{path.name}: a folder inside the stems folder")
            continue
        try:
            item, prefix = _scan_file(path, cue_number, old_frames, rate)
        except Refused as e:
            cue.problems.append(f"{path.name}: {e}")
            continue
        except OSError as e:
            cue.problems.append(f"{path.name}: can't be read ({e.strerror or e})")
            continue
        cue.files.append(item)
        if item.kind == "wav":
            prefixes.add(prefix)
            other = names.setdefault(item.part.casefold(), path.name)
            if other != path.name:
                cue.problems.append(f"{path.name}: same stem as {other}")
    stems = cue.stems
    if not stems and not cue.problems:
        cue.problems.append("no stems in the folder")
    if len(prefixes) > 1:
        cue.problems.append("stems from more than one version: " + "; ".join(sorted(prefixes)))
    if stems:
        if not any(s.part.casefold() == MIX_STEM.casefold() for s in stems):
            cue.problems.append(f"no {MIX_STEM} file")
        lengths = {s.wav.frames for s in stems}
        if len(lengths) > 1:
            common = max(lengths, key=lambda n: sum(s.wav.frames == n for s in stems))
            odd = [s.part for s in stems if s.wav.frames != common]
            cue.problems.append("not all stems are the same length: " + ", ".join(odd))
    return cue


def _scan_file(path: Path, cue_number: str, old_frames: int, rate: str) -> tuple[FileItem, str]:
    stem, suffix = path.stem, path.suffix.lower()
    number = CUE_PREFIX.match(stem)
    if not number or number.group(1).casefold() != cue_number.casefold():
        raise Refused(f"the name doesn't start with {cue_number}")
    if CONFLICT.search(stem):
        raise Refused("looks like a duplicate or a Dropbox conflicted copy")
    tcs = re.findall(r"\d{2}[.:_]\d{2}[.:_]\d{2}[.:_]\d{2}", stem)
    if len(tcs) > 1:
        raise Refused("more than one timecode in the name")
    m = TC_RE.search(stem)
    if m:
        try:
            named = parse_tc(m.group().replace("_", "."), rate)
        except ValueError:
            raise Refused(f"{m.group()} isn't a timecode at {rate} fps") from None
        if named != old_frames:
            raise Refused(f"the name says {m.group()}, but the cue starts at {format_tc(old_frames, rate, '.')}")
    size = path.stat().st_size
    if suffix in (".mid", ".midi"):
        if midi_time_offset(path.read_bytes()):
            raise Refused("the MIDI file has a start timecode inside it")
        return FileItem(path, "midi", "MIDI", size), ""
    if suffix != ".wav":
        raise Refused("not a WAV or MIDI file")
    if not m:
        raise Refused("no timecode in the name")
    part = stem[m.end():].strip()
    if not part:
        raise Refused("no stem name after the timecode")
    return FileItem(path, "wav", part, size, wav=inspect_wav(path, old_frames, rate)), stem[:m.start()].strip()


def freeze(cue: CueFiles) -> None:
    """Fix the exact contents the approval is for."""
    for f in cue.files:
        f.sha = sha256(f.path)


def new_name(path: Path, new_frames: int, rate: str) -> str:
    m = TC_RE.search(path.stem)
    if not m:
        return path.name                    # a MIDI file without a timecode keeps its name
    return path.stem[:m.start()] + format_tc(new_frames, rate, ".") + path.stem[m.end():] + path.suffix


def check_output_root(root: Path, sources: list[Path]) -> None:
    """The new folder must not exist yet, and must not be inside anything live."""
    root = Path(os.path.abspath(root))
    if root.exists():
        raise Refused(f"{root} already exists; copies always go in a new folder")
    real = root.parent.resolve() / root.name
    for part in real.parts:
        if part.casefold() in ("mixdown", "video exports") or part.casefold().startswith("dropbox"):
            raise Refused(f"choose a folder outside “{part}”, where files are picked up automatically")
    for src in sources:
        s = src.resolve()
        if s == real or s in real.parents:
            raise Refused("the new folder can't be inside the originals")


def write_cue(cue: CueFiles, old_frames: int, new_frames: int, rate: str, out_root: Path,
              ffmpeg: str | None, progress=lambda msg: None) -> list[dict]:
    """Copy, re-stamp and check one cue. The cue's folder appears only if every file passes.

    Returns a row per file for the report; a problem anywhere raises Refused after removing
    nothing from the originals and leaving no finished cue folder behind.
    """
    if cue.problems or not cue.files or any(not f.sha for f in cue.files):
        raise Refused("this cue isn't approved")
    now = scan_cue(cue.folder, CUE_PREFIX.match(cue.files[0].path.stem).group(1), old_frames, rate)
    if now.problems or [(f.path, f.size) for f in now.files] != [(f.path, f.size) for f in cue.files]:
        raise Refused("the files in the folder changed since they were approved")
    final = out_root / cue.folder.name
    work = out_root / f"{cue.folder.name} {UNFINISHED}"
    if final.exists():
        raise Refused(f"{final} already exists")
    work.mkdir()
    old_samples, new_samples = frames_to_samples(old_frames, rate), frames_to_samples(new_frames, rate)
    format_tc(new_frames, rate)
    rows, bad = [], []
    try:
        for i, item in enumerate(cue.files, 1):
            progress(f"{cue.folder.name}: {i} of {len(cue.files)}")
            dst = work / new_name(item.path, new_frames, rate)
            if item.kind == "midi":
                if _copy_new(item.path, dst) != item.sha or sha256(dst) != item.sha:
                    raise Refused(f"{item.path.name}: the original changed since it was approved")
                problems, changed = [], []
            else:
                edits = write_copy(item.path, dst, old_samples, new_samples, item.sha)
                problems = verify_copy(item.path, dst, new_frames, rate, item.sha,
                                       (item.wav.audio_offset, item.wav.audio_size), ffmpeg)
                changed = [e.what for e in edits if e.old != e.new]
            bad += [f"{item.path.name}: {p}" for p in problems]
            rows.append({"cue": cue.folder.name, "original": str(item.path), "copy": dst.name,
                         "result": "FAILED" if problems else "OK", "why": "; ".join(problems),
                         "old": format_tc(old_frames, rate), "new": format_tc(new_frames, rate),
                         "changed": ", ".join(changed) or "nothing (copied as it is)",
                         "original_sha256": item.sha, "copy_sha256": sha256(dst)})
        if sorted(p.name for p in work.iterdir()) != sorted(r["copy"] for r in rows):
            bad.append("the finished folder doesn't hold exactly the approved files")
        if bad:
            raise Refused("; ".join(bad))
        os.rename(work, final)
    except BaseException:
        shutil.rmtree(work, ignore_errors=True)      # only ever our own unfinished copies
        raise
    return rows
