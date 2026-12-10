"""The binary form of a Project Logical Editor preset (the <bin name="Preset"> part).

Cubase 15 runs a preset from this binary part and ignores the readable XML next to it
(tested 2026-12-01: an XML-only preset did nothing; Cubase's own binary one worked). The
layout was read from Dmitry's presets and Cubase's factory ones, and the encoder is checked by
rebuilding those byte for byte (test_ple_binary.py).

Layout (little-endian):
  u32 0x4000, u32 1, string info, list actions, list filter, string post-name,
  u32 process type, u32 context, 16 fixed bytes
  list   = u32 10, u16 1, u32 count, objects
  string = u32 length (with the 0 and a UTF-8 byte order mark after the text), bytes
  object = class, u32 size of what follows, fields
  class  = the first time: FE <name> for each parent not yet written (nearest first), then
           FF <name>; each <name> is u32 length, the name and a 0, u16 0.
           Afterwards: 0x80000000 + the byte offset where that class's name was written.
"""

import struct

PARENTS = {
    "leActionTargetTrackOp": ["leActionBase", "CmObject"],
    "leToken": ["CmObject"],
    "leNameTypeTarget": ["leConditionTarget", "leToken", "CmObject"],
    "leMediaTypeTarget": ["leConditionTarget", "leToken", "CmObject"],
    "leContainerTypeTarget": ["leConditionTarget", "leToken", "CmObject"],
    "leFlagsTarget": ["leConditionTarget", "leToken", "CmObject"],
    "LeGenericOpValue": ["UIntValue", "UValue"],
    "LeUIntValue": ["UIntValue", "UValue"],
    "LeMediaTypeValue": ["UIntValue", "UValue"],
    "LeContainerTypeValue": ["UIntValue", "UValue"],
    "LeFlagsValue": ["UIntValue", "UValue"],
    "UStringValue": ["UValue"],
}
TAIL = bytes.fromhex("00000000001100000000000000000000")


class Obj:
    """An object: its class and its fields, each ("u16"|"u32", int), ("str", text) or Obj."""

    def __init__(self, cls, *fields):
        self.cls, self.fields = cls, fields


def _u32(v):
    return struct.pack("<I", v)


def _text(s: str) -> bytes:
    if not s:
        return _u32(0)
    data = s.encode("utf-8") + b"\x00\xef\xbb\xbf"
    return _u32(len(data)) + data


class Writer:
    def __init__(self):
        self.out = bytearray()
        self.seen: dict[str, int] = {}

    def _declare(self, marker: bytes, name: str):
        self.seen[name] = len(self.out)
        n = name.encode() + b"\x00"
        self.out += marker + _u32(len(n)) + n + b"\x00\x00"

    def _cls(self, cls):
        if cls in self.seen:
            self.out += _u32(0x80000000 | self.seen[cls])
            return
        for p in PARENTS.get(cls, []):
            if p not in self.seen:
                self._declare(b"\xfe\xff\xff\xff", p)
        self._declare(b"\xff\xff\xff\xff", cls)

    def obj(self, o: Obj):
        self._cls(o.cls)
        at = len(self.out)
        self.out += b"\x00\x00\x00\x00"           # size, filled in below
        for f in o.fields:
            if isinstance(f, Obj):
                self.obj(f)
            elif f[0] == "u16":
                self.out += struct.pack("<H", f[1])
            elif f[0] == "u32":
                self.out += _u32(f[1])
            elif f[0] == "str":
                self.out += _text(f[1])
        self.out[at:at + 4] = _u32(len(self.out) - at - 4)

    def items(self, objs):
        self.out += _u32(10) + struct.pack("<H", 1) + _u32(len(objs))
        for o in objs:
            self.obj(o)


def encode(actions, filters, process: int, info: str = "", context: int = 1) -> bytes:
    w = Writer()
    w.out += _u32(0x4000) + _u32(1) + _text(info)
    w.items(actions)
    w.items(filters)
    w.out += _text("") + _u32(process) + _u32(context) + TAIL
    return bytes(w.out)


# ── building blocks ──
def uint_value(minimum, maximum, value):
    return Obj("LeUIntValue", ("u32", minimum), ("u32", maximum), ("u32", value))


def track_op(function, value, op_type=4012, value2=(1, 16, 1)):
    return Obj("leActionTargetTrackOp", ("u16", 0), ("u32", function), ("u32", op_type),
               Obj("LeGenericOpValue", ("u32", value)), uint_value(*value2))


def token(digit):
    return Obj("leToken", ("u32", digit))


def condition(cls, condition_type, value: Obj, value2=(0, 0x7FFFFFFF, 0), domain=0):
    return Obj(cls, ("u32", 100), ("u32", condition_type), ("u32", domain), value,
               uint_value(*value2))


def name_is(name, condition_type=200):
    return condition("leNameTypeTarget", condition_type, Obj("UStringValue", ("str", name)),
                     (0, 255, 0))


def media_type_is(val, condition_type=200):
    return condition("leMediaTypeTarget", condition_type, Obj("LeMediaTypeValue", ("u32", val)))


def flags_are(val, condition_type=211, maximum=9):
    """A track flag (Dmitry's Hide_Unhide disabled tracks preset: 8 = disabled)."""
    return condition("leFlagsTarget", condition_type,
                     Obj("LeFlagsValue", ("u32", 0), ("u32", maximum), ("u32", val)))


def container_type_is(val, condition_type=200):
    return condition("leContainerTypeTarget", condition_type,
                     Obj("LeContainerTypeValue", ("u32", val)), (0, 255, 0))


def to_hex_block(data: bytes) -> str:
    """The <bin> text the way Cubase writes it: 32 bytes a line."""
    h = data.hex().upper()
    return "".join(f"\t\t{h[i:i + 64]}" for i in range(0, len(h), 64))
