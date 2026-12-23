"""Find where a cue's picture sits in a new cut, twice: by picture and by sound.

The two searches share nothing but the cue's old position. Each looks through the whole new
film. A cue passes only when

  * every frame of it matches the new film at one single offset, and that offset is clearly
    better than one frame either way and than any other place in the film;
  * the sound, searched separately, gives the same offset to the frame.

Everything else is held, with the reason. `Result.releasable` marks the holds where the start is
still certain (some shots replaced, not enough sound) and a person may decide; there is no way
round the others.

Needs ffmpeg and numpy. The matching works on arrays, so it can be tested without video files.
"""

from __future__ import annotations

import functools
import re
import subprocess
from dataclasses import dataclass, field
from fractions import Fraction
from pathlib import Path

import numpy as np

from bwf_check import RATES

TW, TH = 64, 48                  # thumbnail size kept for every frame
DH, DW = 16, 32                  # what frames are compared at
SR = 8000                        # sound is compared at 8 kHz mono

SAME = 0.45                      # frame distance below this: the same frame (typically 0.03–0.15)
FLAT = 3.0                       # contrast (0–255) under which a frame has nothing to compare
MIN_INFORMATIVE = 48             # frames with something in them that a cue needs
MIN_MARGIN = 0.12                # how much better than the next best place in the film
STEP = 0.01                      # a neighbouring offset counts as worse on a frame from here
WINDOW, HOP = 3.0, 1.5           # seconds
SOUND_OK = 0.6                   # correlation of a window that counts as the same sound
SOUND_TOLERANCE = 0.1            # frames between sound and picture (real cuts agree within 0.001)
MAX_SOUND_LAG = 3.0              # frames a WAV may sit off its own video


class MatchError(Exception):
    pass


# ── Reading video and sound ────────────────────────────────────────────────

@dataclass
class Film:
    path: Path
    thumbs: np.ndarray           # (frames, 48, 64) uint8
    first: Fraction              # time of the first frame, seconds
    start: int | None = None     # confirmed timecode of the first frame, in frames
    sound: np.ndarray | None = None      # the separate WAV, 8 kHz mono
    lag: float = 0.0             # frames the WAV sits late against the video's own sound
    lag_known: bool = False
    embedded_tc: str | None = None

    @property
    def count(self) -> int:
        return len(self.thumbs)


def check_times(times: list[Fraction], rate: str, name: str) -> Fraction:
    """The time of the first frame. Refuses frames that aren't evenly spaced at exactly `rate`."""
    if not times:
        raise MatchError(f"{name}: no video frames could be read")
    frame = 1 / RATES[rate][1]
    for i, t in enumerate(times):
        if abs(t - times[0] - i * frame) > frame / 20:
            raise MatchError(f"{name}: isn't {rate} fps all the way through (first uneven frame: {i})")
    return times[0]


@functools.lru_cache
def every_frame(ffmpeg: str) -> tuple[str, ...]:
    """The option that passes each frame through once, whatever this ffmpeg calls it."""
    for option in (("-fps_mode", "passthrough"), ("-vsync", "0")):
        if subprocess.run([ffmpeg, "-v", "error", "-f", "lavfi", "-i", "color=s=16x16:d=0.1", *option,
                           "-f", "null", "-"], capture_output=True, stdin=subprocess.DEVNULL).returncode == 0:
            return option
    raise MatchError("this version of ffmpeg isn't supported")


def read_film(ffmpeg: str, path: Path, rate: str, cache: Path, progress=lambda done, total: None) -> Film:
    """Decode every frame to a small grey picture, with its time (the frames a player would show)."""
    head = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True,
                          stdin=subprocess.DEVNULL).stderr
    m = re.search(rb"Duration: (\d+):(\d+):(\d+)", head)
    total = int((int(m[1]) * 3600 + int(m[2]) * 60 + int(m[3]) + 1) * RATES[rate][1]) if m else 1
    times_file = cache.with_suffix(".times")
    small = f"scale={TW}:{TH}:flags=area,format=gray"
    option = every_frame(ffmpeg)
    size, n = TW * TH, 0
    with open(cache, "wb") as raw, subprocess.Popen(
            [ffmpeg, "-y", "-v", "error", "-i", str(path), "-filter_complex", f"[0:v:0]{small},split[a][b]",
             "-map", "[a]", *option, "-f", "rawvideo", "-", "-map", "[b]", *option, "-f", "framecrc",
             str(times_file)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            stdin=subprocess.DEVNULL) as proc:
        try:
            while block := proc.stdout.read(size * 256):
                raw.write(block)
                n += len(block)
                progress(min(n // size, total), total)
            code = proc.wait()
        finally:
            proc.kill()
    if code or n % size or not n:
        raise MatchError(f"{path.name}: ffmpeg couldn't read the whole video")
    tb, times = None, []
    for line in times_file.read_text().splitlines():
        if line.startswith("#tb 0:"):
            tb = Fraction(line.split(":", 1)[1].strip())
        elif line[:1] == "0":
            times.append(int(line.split(",")[2]) * tb)
    times_file.unlink()
    if len(times) != n // size:
        raise MatchError(f"{path.name}: the number of frames isn't certain")
    first = check_times(times, rate, path.name)
    thumbs = np.memmap(cache, np.uint8, "r", shape=(len(times), TH, TW))
    return Film(path, thumbs, first, embedded_tc=embedded_timecode(ffmpeg, path))


def embedded_timecode(ffmpeg: str, path: Path) -> str | None:
    run = subprocess.run([ffmpeg, "-hide_banner", "-i", str(path)], capture_output=True,
                         stdin=subprocess.DEVNULL)
    m = re.search(rb"timecode\s*:\s*(\d\d:\d\d:\d\d[:;]\d\d)", run.stderr)
    return m.group(1).decode() if m else None


def read_sound(ffmpeg: str, path: Path, start_at: Fraction | None = None) -> np.ndarray | None:
    """8 kHz mono, or None if there is no sound. For a video, silence is added or cut at the
    start so that sample 0 is its first frame (start_at)."""
    align = ["-af", "aresample=async=1:first_pts=0"] if start_at is not None else []
    run = subprocess.run([ffmpeg, "-v", "error", "-i", str(path), "-map", "0:a:0?", *align, "-ac", "1",
                          "-ar", str(SR), "-f", "f32le", "-"], capture_output=True, stdin=subprocess.DEVNULL)
    if not run.stdout:
        return None
    x = np.frombuffer(run.stdout, np.float32)
    if start_at:
        cut = round(start_at * SR)
        x = x[cut:] if cut > 0 else np.concatenate([np.zeros(-cut, np.float32), x])
    return x


def grab_frame(ffmpeg: str, film: Film, index: int, rate: str, width: int = 960) -> bytes:
    """One full frame as JPEG, checked to be exactly that frame of the analysed ones."""
    if not 0 <= index < film.count:
        raise MatchError("frame outside the film")
    frame = 1 / RATES[rate][1]
    at = film.first + index * frame - frame / 2
    seek = ["-ss", f"{float(at):.6f}"] if index else []
    run = subprocess.run([ffmpeg, "-v", "error", *seek, "-i", str(film.path), "-map", "0:v:0",
                          "-frames:v", "1", "-vf", f"scale={TW}:{TH}:flags=area,format=gray",
                          "-f", "rawvideo", "-"], capture_output=True, stdin=subprocess.DEVNULL)
    if len(run.stdout) != TW * TH:
        raise MatchError(f"couldn't read frame {index} of {film.path.name}")
    got = np.frombuffer(run.stdout, np.uint8).reshape(TH, TW).astype(np.int16)
    off = {k: np.abs(got - film.thumbs[index + k]).mean() for k in (-1, 0, 1) if 0 <= index + k < film.count}
    if off[0] > 1.5 or min(off.values()) < off[0] - 0.05:
        raise MatchError(f"{film.path.name}: seeking to frame {index} gave a different frame")
    run = subprocess.run([ffmpeg, "-v", "error", *seek, "-i", str(film.path), "-map", "0:v:0",
                          "-frames:v", "1", "-vf", f"scale={width}:-2", "-q:v", "4", "-f", "mjpeg", "-"],
                         capture_output=True, stdin=subprocess.DEVNULL)
    if not run.stdout.startswith(b"\xff\xd8"):
        raise MatchError(f"couldn't read frame {index} of {film.path.name}")
    return run.stdout


# ── Picture ────────────────────────────────────────────────────────────────

def active_rows(thumbs: np.ndarray) -> tuple[float, float]:
    """The rows that hold picture (not letterbox), to a fraction of a row. The median across the
    width ignores a burnt-in timecode in the black."""
    sample = np.asarray(thumbs[np.linspace(0, len(thumbs) - 1, min(len(thumbs), 400)).astype(int)], np.float32)
    level = np.median(np.percentile(sample, 90, axis=0), axis=1)
    inside = np.median(level[TH // 3:2 * TH // 3])
    black = min(level.min(), 20)
    on = np.clip((level - black) / max(inside - black, 1), 0, 1)
    rows = np.flatnonzero(on > 0.7)
    if inside - black < 8 or not len(rows):
        return 0.0, float(TH)
    top, bottom = rows[0], rows[-1] + 1
    a = top - (on[top - 1] if top and on[top - 1] > 0.1 else 0)
    b = bottom + (on[bottom] if bottom < TH and on[bottom] > 0.1 else 0)
    return float(a), float(b)


def _weights(a: float, b: float, n: int, size: int) -> np.ndarray:
    """(n, size) matrix averaging rows a..b of `size` into n equal bands."""
    edges = np.linspace(a, b, n + 1)
    w = np.clip(np.minimum(edges[1:, None], np.arange(1, size + 1)) -
                np.maximum(edges[:-1, None], np.arange(size)), 0, None)
    return (w / w.sum(1, keepdims=True)).astype(np.float32)


def describe(thumbs: np.ndarray, rows: tuple[float, float]) -> tuple[np.ndarray, np.ndarray]:
    """(frames, 512) brightness patterns with level and contrast taken out, and each contrast."""
    out = np.empty((len(thumbs), DH * DW), np.float32)
    sd = np.empty(len(thumbs), np.float32)
    w = _weights(*rows, DH, TH)
    for i in range(0, len(thumbs), 4096):
        x = np.asarray(thumbs[i:i + 4096], np.float32)
        x = np.einsum("rh,nhw->nrw", w, x).reshape(len(x), DH, DW, TW // DW).mean(3).reshape(len(x), -1)
        x -= x.mean(1, keepdims=True)
        s = x.std(1)
        out[i:i + len(x)] = x / np.maximum(s, FLAT)[:, None]
        sd[i:i + len(x)] = s
    return out, sd


@dataclass
class Picture:
    desc: np.ndarray             # (frames, 512)
    sd: np.ndarray
    coarse: np.ndarray           # (frames, 128) unit vectors for searching

    @classmethod
    def of(cls, thumbs: np.ndarray) -> "Picture":
        desc, sd = describe(thumbs, active_rows(thumbs))
        c = desc.reshape(-1, DH // 2, 2, DW // 2, 2).mean((2, 4)).reshape(len(desc), -1)
        c = c / np.maximum(np.linalg.norm(c, axis=1, keepdims=True), 1e-6)
        c[sd < FLAT] = 0
        return cls(desc, sd, c)


def distance(old: Picture, new: Picture, a: int, b: int, d: int) -> np.ndarray:
    """Per-frame distance of old[a:b] against new[a+d:b+d]; the worst eighth of the picture is
    left out, so a burnt-in number or a logo doesn't decide. Outside the film: infinite."""
    out = np.full(b - a, np.inf, np.float32)
    lo, hi = max(a, -d), min(b, len(new.desc) - d)
    keep = DH * DW * 7 // 8
    for i in range(lo, hi, 2048):
        j = min(i + 2048, hi)
        diff = np.abs(old.desc[i:j] - new.desc[i + d:j + d])
        out[i - a:j - a] = np.partition(diff, keep, axis=1)[:, :keep].mean(1)
    return out


def probes(old: Picture, a: int, b: int, n: int) -> np.ndarray:
    good = a + np.flatnonzero(old.sd[a:b] >= FLAT)
    if len(good) == 0:
        return good
    return np.unique(good[np.linspace(0, len(good) - 1, min(n, len(good))).astype(int)])


def search_picture(old: Picture, new: Picture, a: int, b: int, n: int = 48) -> tuple[int, float, float] | None:
    """(best offset, its score, the best score anywhere else) over the whole new film."""
    at = probes(old, a, b, n)
    if len(at) < 4 or len(new.coarse) < b - a:
        return None
    score = new.coarse @ old.coarse[at].T                    # (new frames, probes)
    offsets = np.arange(-a, len(new.coarse) - b + 1)
    total = np.zeros(len(offsets), np.float32)
    for k, p in enumerate(at):
        total += score[offsets[0] + p:offsets[-1] + p + 1, k]
    total /= len(at)
    # In a slow scene many neighbouring offsets score alike: compare the best few hundred in detail.
    fine = probes(old, a, b, 96)
    close = np.flatnonzero(total >= total.max() - 0.1)
    close = close[np.argsort(-total[close])[:400]]
    detail = [np.minimum(np.abs(new.desc[fine + offsets[i]] - old.desc[fine]).mean(1), 1.0).mean() for i in close]
    best = int(close[int(np.argmin(detail))])
    away = np.abs(np.arange(len(total)) - best) > 36
    return int(offsets[best]), float(total[best]), float(total[away].max()) if away.any() else 0.0


# ── Sound ──────────────────────────────────────────────────────────────────

def emphasise(x: np.ndarray) -> np.ndarray:
    return np.diff(x, prepend=x[:1]).astype(np.float32)


def _fast_len(n: int) -> int:
    return 1 << (n - 1).bit_length()


def correlate(template: np.ndarray, x: np.ndarray) -> np.ndarray:
    """Normalised correlation of template at every start position in x."""
    n = _fast_len(len(x) + len(template))
    t = template - template.mean()
    c = np.fft.irfft(np.fft.rfft(x, n) * np.conj(np.fft.rfft(t, n)), n)[:len(x) - len(t) + 1]
    e = np.concatenate([[0.0], np.cumsum(x.astype(np.float64) ** 2)])
    e = np.sqrt(np.maximum(e[len(t):] - e[:-len(t)], 1e-12)) * max(float(np.linalg.norm(t)), 1e-9)
    # Near-silence in x would make noise look like a match.
    return (c / np.maximum(e, 1e-3 * e.max())).astype(np.float32)


class SoundIndex:
    """The new film's sound, ready for searching all of it (at 2 kHz)."""
    DOWN = 4

    def __init__(self, x: np.ndarray):
        self.fine = emphasise(x)
        self.low = emphasise(self.down(x))
        self.n = _fast_len(len(self.low) + 60 * SR // self.DOWN)
        self.spec = np.fft.rfft(self.low, self.n)
        self.energy = np.concatenate([[0.0], np.cumsum(self.low.astype(np.float64) ** 2)])

    @classmethod
    def down(cls, x: np.ndarray) -> np.ndarray:
        x = x[:len(x) // cls.DOWN * cls.DOWN]
        return x.reshape(-1, cls.DOWN).mean(1)

    def search(self, piece: np.ndarray) -> tuple[int, float, float] | None:
        """(position in 8 kHz samples, correlation, the best anywhere else)."""
        t = emphasise(self.down(piece))
        t = t - t.mean()
        norm = float(np.linalg.norm(t))
        if norm < 1e-4 * len(t) ** 0.5 or len(t) >= len(self.low):
            return None
        c = np.fft.irfft(self.spec * np.conj(np.fft.rfft(t, self.n)), self.n)[:len(self.low) - len(t) + 1]
        e = np.sqrt(np.maximum(self.energy[len(t):] - self.energy[:-len(t)], 1e-12)) * norm
        c = c / np.maximum(e, 1e-3 * e.max())
        i = int(c.argmax())
        other = c.copy()
        near = SR // self.DOWN
        other[max(0, i - near):i + near] = 0
        return i * self.DOWN, float(c[i]), float(other.max())


def refine(old: np.ndarray, new: np.ndarray, at: int, length: int, offset: int, reach: int) -> tuple[float, float] | None:
    """(offset in samples to a fraction, correlation) of old[at:at+length] near new[at+offset]."""
    lo = at + offset - reach
    if at < 0 or at + length > len(old) or lo < 0 or lo + length + 2 * reach > len(new):
        return None
    t = old[at:at + length]
    if float(np.sqrt(np.mean(t ** 2))) < 2e-5:
        return None
    c = correlate(t, new[lo:lo + length + 2 * reach])
    i = int(c.argmax())
    frac = 0.0
    if 0 < i < len(c) - 1:
        y0, y1, y2 = float(c[i - 1]), float(c[i]), float(c[i + 1])
        if y0 - 2 * y1 + y2 < 0:
            frac = 0.5 * (y0 - y2) / (y0 - 2 * y1 + y2)
    else:
        return None                                       # still rising at the edge
    return offset - reach + i + frac, float(c[i])


def samples_per_frame(rate: str) -> float:
    return float(SR / RATES[rate][1])


def sound_lag(wav: np.ndarray, own: np.ndarray | None, rate: str) -> tuple[float, bool]:
    """How many frames the separate WAV sits late against the video's own sound."""
    if own is None:
        return 0.0, False
    w, v, spf = emphasise(wav), emphasise(own), samples_per_frame(rate)
    length, reach = int(8 * SR), int(MAX_SOUND_LAG * spf) + 8
    found = []
    for at in np.linspace(reach, min(len(w), len(v)) - length - reach - 1, 60).astype(int):
        if at < reach:
            continue
        r = refine(v, w, int(at), length, 0, reach)
        if r and r[1] >= 0.5:
            found.append(r[0] / spf)
    if len(found) < 5:
        return 0.0, False
    mid = float(np.median(found))
    steady = np.mean(np.abs(np.array(found) - mid) < 0.1)
    if steady < 0.8:
        raise MatchError("the sound file and the video's own sound drift apart")
    return mid, True


@dataclass
class SoundMatch:
    offset: float | None         # frames
    windows: int = 0             # windows that agree
    total: int = 0
    elsewhere: int = 0           # pieces clearly found at another offset
    spread: float = 0.0


def match_sound(old: np.ndarray, index: SoundIndex, a: float, b: float, rate: str) -> SoundMatch:
    """Search the cue's sound (frames a..b of the old film) through the whole new film."""
    spf = samples_per_frame(rate)
    s, e = max(0, round(a * spf)), min(len(old), round(b * spf))
    pieces = max(1, min(6, (e - s) // (15 * SR)))
    found = []
    for i in range(pieces):
        p, q = s + (e - s) * i // pieces, s + (e - s) * (i + 1) // pieces
        q = min(q, p + 59 * SR)
        hit = index.search(old[p:q]) if q - p >= 4 * SR else None
        if hit and hit[1] >= 0.25 and hit[1] >= 1.5 * hit[2]:
            found.append((hit[0] - p, hit[1], q - p))
    if not found:
        return SoundMatch(None)
    # The offset most of the sound agrees on (within half a frame at this coarse step).
    votes = [sum(n for o2, _, n in found if abs(o2 - o) < spf / 2) for o, _, _ in found]
    base = found[int(np.argmax(votes))][0]
    elsewhere = sum(abs(o - base) >= spf / 2 for o, _, _ in found)
    fine_old, length, reach = emphasise(old), int(WINDOW * SR), int(spf * 3.5)
    offs, total = [], 0
    for at in range(s, e - length + 1, int(HOP * SR)):
        total += 1
        r = refine(fine_old, index.fine, at, length, base, reach)
        if r and r[1] >= SOUND_OK:
            offs.append(r[0] / spf)
    if not offs:
        return SoundMatch(None, 0, total, elsewhere)
    mid = float(np.median(offs))
    dev = np.abs(np.array(offs) - mid)
    return SoundMatch(mid, int((dev < 0.15).sum()), total, elsewhere, float(dev.max()))


# ── Verdict ────────────────────────────────────────────────────────────────

@dataclass
class Result:
    offset: int | None = None            # whole frames from old position to new, by picture
    kind: str = "held"                   # "moved", "shots", "length", "held"
    hard: list[str] = field(default_factory=list)        # held, and nothing but a new match helps
    soft: list[str] = field(default_factory=list)        # held, but a person may decide
    matched: int = 0
    frames: int = 0
    margin: float = 0.0
    typical: float = 0.0                 # median frame distance
    changed: list[tuple[int, int]] = field(default_factory=list)   # frames into the cue
    sound: SoundMatch | None = None
    sound_vs_picture: float | None = None

    lost: str | None = None              # why the exact frame isn't certain from the picture alone

    @property
    def reasons(self) -> list[str]:
        """Why it's held; empty = passed."""
        return self.hard + self.soft

    @property
    def releasable(self) -> bool:
        return bool(self.soft) and not self.hard

    @property
    def ok(self) -> bool:
        return not self.reasons


def runs(mask: np.ndarray, join: int = 12) -> list[tuple[int, int]]:
    out: list[tuple[int, int]] = []
    for i in np.flatnonzero(mask):
        if out and i - out[-1][1] <= join:
            out[-1] = (out[-1][0], int(i) + 1)
        else:
            out.append((int(i), int(i) + 1))
    return out


def match_cue(old: Film, op: Picture, new: Film, np_: Picture, index: SoundIndex | None,
              a: int, b: int, rate: str) -> Result:
    """Where old frames a..b sit in the new film."""
    r = Result(frames=b - a)
    if a < 0 or a > old.count - 24 or b - a < 24:
        r.hard.append("the cue doesn't lie inside this old cut")
        return r
    past_end, b = b > old.count, min(b, old.count)       # music can ring on after the last picture
    r.frames = b - a
    hit = search_picture(op, np_, a, b)
    if hit is None:
        r.hard.append("almost nothing visible in the picture to compare")
        return r
    d, score, other = hit
    r.margin = score - other
    # The search is coarse: settle on the frame by comparing every frame at each nearby offset.
    near = {k: distance(op, np_, a, b, d + k) for k in range(-6, 7)}
    seen = op.sd[a:b] >= FLAT
    k = min(near, key=lambda k: np.minimum(near[k][seen], 1.0).mean())
    d += k
    dist = near[k]
    same = dist < SAME
    if seen.any():
        r.typical = float(np.median(dist[seen]))
    r.matched = int((same & seen).sum())
    if r.matched < max(MIN_INFORMATIVE, 0.25 * seen.sum()):
        r.hard.append("this picture isn't in the new cut")
        return r
    r.offset = d
    # Frames without contrast must at least be as dark or bright as before.
    flat_ok = np.ones(b - a, bool)
    lo, hi = max(0, a + d), min(new.count, b + d)
    level_new = np.asarray(new.thumbs[lo:hi], np.float32).reshape(hi - lo, -1).std(1)
    pos = np.arange(lo - d - a, hi - d - a)
    flat_ok[pos] = level_new < 4 * FLAT + 6
    changed = np.where(seen, ~same, ~flat_ok) | ~np.isfinite(dist)
    r.changed = runs(changed)

    hard, soft = r.hard, r.soft
    if r.margin < MIN_MARGIN:
        hard.append("the same picture appears more than once in the new cut")
    if past_end:
        soft.append("the cue runs on past the end of the old cut")
    r.lost = _one_frame_test(near, k, seen & same)
    # Stretches that sit at another offset. If the cue is in sync on both sides of one, a shot was
    # changed; if it never comes back (or never was), the cue's length changed.
    exact = same & seen & (dist <= np.min(np.stack(list(near.values())), axis=0) + 0.02)
    slips = _slips(near, k, seen) + _other_offsets(op, np_, a, b, d, r.changed)
    lasting = [x for x in sorted(slips) if exact[:x[0]].sum() < 24 or exact[x[1]:].sum() < 24]
    if lasting:
        r.kind = "length"
        hard.append("the length changed inside the cue: " + "; ".join(
            f"{by:+d} frame{'s' if abs(by) != 1 else ''} around {_clock(s, rate)}" for s, _, by in lasting[:3]))
    elif r.changed or slips:
        r.kind = "shots"
        places = runs(np.isin(np.arange(b - a), [i for s, e in [x[:2] for x in slips] + r.changed
                                                 for i in range(s, e)]))
        soft.append("the picture changed inside the cue at " +
                    ", ".join(f"{_clock(s, rate)} ({_long(e - s, rate)})" for s, e in places[:6]) +
                    (f" and {len(places) - 6} more places" if len(places) > 6 else ""))
    else:
        r.kind = "moved"
    if index is None or old.sound is None:
        soft.append("no sound to check the picture against")
    else:
        s = r.sound = match_sound(old.sound, index, a + old.lag, b + old.lag, rate)
        if s.offset is None or s.windows < 3:
            soft.append("not enough matching sound to check the picture against")
        else:
            r.sound_vs_picture = s.offset - (d + new.lag - old.lag)
            if s.elsewhere:
                hard.append("part of the sound is found at a different place in the new cut")
            if s.spread > SOUND_TOLERANCE:
                hard.append(f"the sound shifts by up to {s.spread:.2f} frames inside the cue")
    if old.lag_known and new.lag_known:
        judge_sound(r)
    return r


def judge_sound(r: Result, lag: float = 0.0) -> None:
    """The last word on a match: do sound and picture give the same frame?"""
    if r.offset is None:
        return
    if r.sound_vs_picture is not None and abs(r.sound_vs_picture - lag) > SOUND_TOLERANCE:
        r.hard.append(f"sound and picture disagree by {r.sound_vs_picture - lag:+.2f} frames")
    if r.lost:
        # The sound can still settle it for a person to decide; on its own it isn't enough to pass.
        (r.hard if r.sound_vs_picture is None else r.soft).append(r.lost)
    if r.hard and r.kind != "length":
        r.kind = "held"


def judge_reel(results: list[Result]) -> float | None:
    """For an old cut whose video has no sound of its own (match_cue left the comparison open).

    The WAV may then sit a constant part of a frame off the picture. That can't be measured on
    its own, but it is the same for every cue, so three or more cues must agree on it to a
    twentieth of a frame. Returns it, or None (and holds every cue) if they don't."""
    found = [r.sound_vs_picture for r in results if r.sound_vs_picture is not None and not r.hard]
    mid = float(np.median(found)) if found else 0.0
    if sum(abs(x - mid) < 0.05 for x in found) < 3 or abs(mid) > 0.75:
        for r in results:
            if r.offset is not None:
                r.soft.append("the old video has no sound, so its WAV can't be lined up with the picture")
                judge_sound(r, r.sound_vs_picture or 0.0)
        return None
    for r in results:
        judge_sound(r, mid)
    return mid


def _one_frame_test(near: dict[int, np.ndarray], k: int, use: np.ndarray) -> str | None:
    """Every offset within three frames must be clearly worse than k on real evidence."""
    for step in (-3, -2, -1, 1, 2, 3):
        if k + step not in near:
            return "the exact frame isn't certain"
        gap = np.minimum(near[k + step][use], 1.5) - near[k][use]
        worse, better = int((gap > STEP).sum()), int((gap < -STEP).sum())
        if worse < 24 or better * 5 > worse:
            return "too little movement or cuts to be sure of the exact frame"
    return None


def _slips(near: dict[int, np.ndarray], k: int, seen: np.ndarray) -> list[tuple[int, int, int]]:
    """[(first frame, end, frames off)]: seconds of the cue that plainly fit a frame or more to
    the side, which is how a small trim shows."""
    out: list[tuple[int, int, int]] = []
    for i in range(0, len(seen) - 11, 12):
        part = np.flatnonzero(seen[i:i + 24]) + i
        if len(part) < 12:
            continue
        here = float(np.median(near[k][part]))
        for step in sorted(near, key=lambda o: abs(o - k)):
            there = float(np.median(near[step][part]))
            if (step != k and there < min(SAME, 0.7 * here)
                    and np.mean(near[k][part] - near[step][part] > STEP) > 0.75):
                if out and out[-1][2] == step - k and i <= out[-1][1]:
                    out[-1] = (out[-1][0], int(part[-1]) + 1, step - k)
                else:
                    out.append((i, int(part[-1]) + 1, step - k))
                break
    return out


def _other_offsets(op: Picture, np_: Picture, a: int, b: int, d: int,
                   changed: list[tuple[int, int]]) -> list[tuple[int, int, int]]:
    """Changed stretches of the cue that are in the new film at another offset nearby."""
    out = []
    for s, e in changed:
        for p in range(s, e, 96):
            q = min(p + 96, e)
            if q - p < 16:
                continue
            hit = search_picture(op, np_, a + p, a + q, 12)
            if not hit or hit[1] < 0.8:
                continue
            best = min(range(hit[0] - 3, hit[0] + 4),
                       key=lambda o: np.minimum(distance(op, np_, a + p, a + q, o), 1).mean())
            # A shot that merely turns up far away was replaced, not shifted with the cue.
            if (best != d and abs(best - d) <= 2 * (b - a)
                    and (distance(op, np_, a + p, a + q, best) < SAME).mean() > 0.8):
                out.append((p, q, best - d))
    return out


def _clock(frames: int, rate: str) -> str:
    s = frames // RATES[rate][0]
    return f"{s // 60}:{s % 60:02d}"


def _long(frames: int, rate: str) -> str:
    nominal = RATES[rate][0]
    return f"{frames} frame{'s' if frames != 1 else ''}" if frames < nominal else f"{frames / nominal:.1f} s"
