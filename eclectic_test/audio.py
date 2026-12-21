"""Test signals, WAV reading/writing and the null maths for the Eclectic test bench.

Pure Python (no numpy): the files are a few seconds long, so this stays fast enough.
Signals are deterministic (fixed seeds), so two runs of the bench write the same sources.
"""

import math
import random
import struct
from array import array
from pathlib import Path

SILENT = -150.0


# ---- signals: each returns (left, right) as lists of floats ----

def _stereo(mono, width=0.0):
    if not width:
        return list(mono), list(mono)
    l = [x * (1 - width) for x in mono]
    return l, list(mono)


def tone(rate, secs, freqs, amp=0.2, swell=True):
    """A sustained chord, swelling in and out (strings/brass stand-in)."""
    n = int(rate * secs)
    out = [0.0] * n
    for i in range(n):
        t = i / rate
        env = math.sin(math.pi * i / n) if swell else 1.0
        out[i] = amp * env * sum(math.sin(2 * math.pi * f * t) for f in freqs) / len(freqs)
    return _stereo(out)


def hits(rate, secs, every, offset=0.0, freq=60.0, decay=12.0, amp=0.6, noise=0.0, seed=1):
    """Decaying hits every `every` seconds (kick: low sine; snare/hat: noise)."""
    n = int(rate * secs)
    rnd = random.Random(seed)
    out = [0.0] * n
    start = offset
    while start < secs:
        s = int(start * rate)
        for i in range(s, min(n, s + int(rate * 0.4))):
            t = (i - s) / rate
            env = math.exp(-decay * t)
            v = (1 - noise) * math.sin(2 * math.pi * freq * t) + noise * (rnd.random() * 2 - 1)
            out[i] += amp * env * v
        start += every
    return _stereo(out)


def clicks(rate, secs, at=(0.0, 2.0, 4.0), amp=0.5):
    """Single-sample impulses: the first one sits on sample 0 (export first-block check)."""
    n = int(rate * secs)
    out = [0.0] * n
    for t in at:
        i = int(round(t * rate))
        if i < n:
            out[i] = amp
    return list(out), list(out)


def sine(rate, secs, freq=440.0, amp=0.25):
    n = int(rate * secs)
    out = [amp * math.sin(2 * math.pi * freq * i / rate) for i in range(n)]
    return list(out), list(out)


# ---- WAV I/O ----

def write_wav(path: Path, rate: int, chans, bits: int = 32):
    """Write float32 (bits=32) or 24-bit PCM stereo/mono WAV."""
    n = len(chans[0])
    nch = len(chans)
    if bits == 32:
        data = array("f", (chans[c][i] for i in range(n) for c in range(nch)))
        if data.itemsize != 4:
            raise RuntimeError("float32 array expected")
        raw = data.tobytes() if struct.pack("=H", 1) == struct.pack("<H", 1) else _swap(data)
        fmt_tag, block = 3, 4 * nch
    else:
        buf = bytearray()
        for i in range(n):
            for c in range(nch):
                v = max(-1.0, min(1.0, chans[c][i]))
                buf += int(round(v * 8388607)).to_bytes(3, "little", signed=True)
        raw, fmt_tag, block = bytes(buf), 1, 3 * nch
    fmt = struct.pack("<HHIIHH", fmt_tag, nch, rate, rate * block, block, bits)
    body = b"WAVE" + b"fmt " + struct.pack("<I", len(fmt)) + fmt + b"data" + struct.pack("<I", len(raw)) + raw
    Path(path).write_bytes(b"RIFF" + struct.pack("<I", len(body)) + body)


def _swap(a: array) -> bytes:
    b = array(a.typecode, a)
    b.byteswap()
    return b.tobytes()


class Wav:
    def __init__(self, rate, chans, bits, fmt_tag, bext_time_ref=None, frames=0):
        self.rate, self.chans, self.bits, self.fmt_tag = rate, chans, bits, fmt_tag
        self.bext_time_ref = bext_time_ref
        self.frames = frames

    @property
    def mono(self):
        """Left + right, so a stereo difference anywhere counts."""
        if len(self.chans) == 1:
            return self.chans[0]
        return [a + b for a, b in zip(self.chans[0], self.chans[1])]


def read_wav(path: Path) -> Wav:
    b = Path(path).read_bytes()
    if b[:4] not in (b"RIFF", b"RF64") or b[8:12] != b"WAVE":
        raise ValueError(f"{Path(path).name}: not a WAV file")
    pos, fmt, data, bext = 12, None, None, None
    while pos + 8 <= len(b):
        tag, size = b[pos:pos + 4], struct.unpack_from("<I", b, pos + 4)[0]
        body = pos + 8
        if tag == b"data" and (size == 0xFFFFFFFF or body + size > len(b)):
            size = len(b) - body
        if tag == b"fmt ":
            fmt = b[body:body + size]
        elif tag == b"data":
            data = b[body:body + size]
        elif tag == b"bext" and size >= 346:
            lo, hi = struct.unpack_from("<II", b, body + 338)
            bext = lo + (hi << 32)
        pos = body + size + (size & 1)
    if fmt is None or data is None:
        raise ValueError(f"{Path(path).name}: no fmt or data chunk")
    tag, nch, rate, _, block, bits = struct.unpack_from("<HHIIHH", fmt, 0)
    if tag == 0xFFFE and len(fmt) >= 26:
        tag = struct.unpack_from("<H", fmt, 24)[0]
    frames = len(data) // block if block else 0
    data = data[:frames * block]
    if tag == 3 and bits == 32:
        a = array("f")
        a.frombytes(data)
        if struct.pack("=H", 1) != struct.pack("<H", 1):
            a.byteswap()
        vals = a
    elif tag == 3 and bits == 64:
        a = array("d")
        a.frombytes(data)
        vals = a
    elif tag == 1 and bits == 16:
        a = array("h")
        a.frombytes(data)
        vals = [v / 32768.0 for v in a]
    elif tag == 1 and bits == 24:
        vals = [int.from_bytes(data[i:i + 3], "little", signed=True) / 8388608.0
                for i in range(0, len(data), 3)]
    elif tag == 1 and bits == 32:
        a = array("i")
        a.frombytes(data)
        vals = [v / 2147483648.0 for v in a]
    else:
        raise ValueError(f"{Path(path).name}: unsupported format {tag}/{bits}")
    chans = [list(vals[c::nch]) for c in range(nch)]
    return Wav(rate, chans, bits, tag, bext, frames)


# ---- measurements ----

def rms(x) -> float:
    return math.sqrt(sum(v * v for v in x) / len(x)) if len(x) else 0.0


def db(v: float) -> float:
    return 20 * math.log10(v) if v > 0 else SILENT


def summed(signals, n=None):
    n = min(len(s) for s in signals) if n is None else n
    out = [0.0] * n
    for s in signals:
        for i in range(n):
            out[i] += s[i]
    return out


def residual_db(parts, target, scale=1.0) -> float:
    """How far the parts summed (times scale) are from target, in dB relative to target.
    -60 or lower = they null; 0 = nothing in common."""
    n = min([len(target)] + [len(p) for p in parts])
    s = summed(parts, n) if parts else [0.0] * n
    diff = [scale * s[i] - target[i] for i in range(n)]
    ref = rms(target[:n])
    if ref == 0:
        return SILENT if rms(diff) == 0 else 0.0
    return db(rms(diff) / ref)


def fit_gain(x, ref) -> tuple[float, float]:
    """Best single gain g so that g*ref ≈ x. Returns (g in dB, residual in dB relative to x)."""
    n = min(len(x), len(ref))
    xr = sum(x[i] * ref[i] for i in range(n))
    rr = sum(ref[i] * ref[i] for i in range(n))
    if rr == 0:
        return SILENT, 0.0
    g = xr / rr
    diff = [x[i] - g * ref[i] for i in range(n)]
    base = rms(x[:n])
    return db(abs(g)), (db(rms(diff) / base) if base else SILENT)


def peaks(x, threshold) -> list[int]:
    """Sample positions where |x| rises above threshold (one per burst)."""
    out, above = [], False
    for i, v in enumerate(x):
        if abs(v) > threshold and not above:
            out.append(i)
            above = True
        elif abs(v) <= threshold * 0.1:
            above = False
    return out


def max_diff(a, b) -> float:
    n = min(len(a), len(b))
    return max((abs(a[i] - b[i]) for i in range(n)), default=0.0)


def lag(a, b, maxlag=256, n=None) -> int:
    """Shift of b against a, in samples (positive = b is late), from the best correlation over
    the first n samples. Used to see whether a plug-in's latency moved the mix."""
    n = min(len(a), len(b)) - maxlag if n is None else min(n, len(a), len(b) - maxlag)
    best, at = None, 0
    for k in range(-maxlag, maxlag + 1):
        lo = max(0, -k)
        c = sum(a[i] * b[i + k] for i in range(lo, n))
        if best is None or c > best:
            best, at = c, k
    return at
