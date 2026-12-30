"""Every track's sends in a saved .cpr (read-only).

A mixer channel holds one SendFolder with an array of slots. A slot, in the file's order:
    RuntimeID, On (= 1; the key is absent when the slot is off), Volume {Value, AnchorValue: dB},
    Output {Value: bus uid, 0 = empty}, Panner {...}, OldOn
Some channels carry a second SendFolder, an old copy with stale uids: only the first counts.
Calibrated on 2m27's VP Cello Solo against Cubase's own window (2026-12-30).

    read_sends(b, folder_plan.read(b)["tracks"])
        -> one list per track: {"slot" 1-8, "to" group/FX channel or None, "on", "db"}
"""

import bisect
import struct

import cpr_routing as cr

FOLDER = b"\x00\x00\x00\x0bSendFolder\x00\x00\x02"
SLOTS = b"\x00\x00\x00\x05Slot\x00\x00\x02\x00\x05"
SEND_OUT = b"\x00\x00\x00\x07Output\x00\x00\x02\x00\x06\x00\x00\x00\x01\x00\x00\x00\x06Value\x00\x00\x01"
ON = b"\x00\x00\x00\x03On\x00\x00\x01"
VOLUME = b"\x00\x00\x00\x07Volume\x00\x00\x02"
ANCHOR = b"\x00\x00\x00\x0cAnchorValue\x00\x00\x04"
SLOT_MAX = 3000          # a slot takes about 1200 bytes


def folder_sends(b: bytes, at: int) -> list[dict]:
    """The used slots of the SendFolder at `at`: {"slot", "uid", "on", "db"}."""
    s = b.find(SLOTS, at, at + 400)
    if s < 0:
        return []
    a = s + len(SLOTS)
    count = int.from_bytes(b[a:a + 4], "big")
    out = []
    for n in range(1, min(count, 16) + 1):
        o = b.find(SEND_OUT, a, a + SLOT_MAX)
        if o < 0:
            break
        end = o + len(SEND_OUT) + 8
        uid = int.from_bytes(b[end - 8:end], "big")
        # the previous slot's panner and OldOn lie between a and this slot's own keys
        v = b.rfind(VOLUME, a, o)
        if uid and v >= 0:
            on = b.find(ON, max(a, v - 200), v)
            db = b.find(ANCHOR, v, o)
            out.append({"slot": n, "uid": uid,
                        "on": on >= 0 and int.from_bytes(b[on + len(ON):on + len(ON) + 8], "big") == 1,
                        "db": struct.unpack(">d", b[db + len(ANCHOR):db + len(ANCHOR) + 8])[0] if db >= 0 else None})
        a = end
    return out


def _channels(b: bytes) -> list[tuple[int, str]]:
    """(position, name) of every mixer channel."""
    out = []
    for c in cr._positions(b, cr.CHANNEL):
        sv = b.find(cr.STRING_VALUE, c, c + 300)
        if sv >= 0:
            j = sv + len(cr.STRING_VALUE)
            out.append((c, b[j + 1:j + b[j]].split(b"\x00")[0].decode("utf-8", "replace").strip()))
    return out


def read_sends(b: bytes, tracks: list[dict]) -> list[list[dict]]:
    """The sends of each of folder_plan.read's tracks, in the same order."""
    names = cr.group_names(b)
    folders = cr._positions(b, FOLDER)
    chans = _channels(b)
    out = []
    for i, t in enumerate(tracks):
        z = tracks[i + 1]["at"] if i + 1 < len(tracks) else len(b)
        mine = []
        k = bisect.bisect_left(chans, (t["at"], ""))
        # its channel is inside its own rows; or further on: versions of one track can have other
        # names (Baritone Sax, then Sax) and the channel, named like one of them, follows the last
        if k < len(chans) and (chans[k][0] < z or chans[k][1] == t["name"].strip()):
            f = bisect.bisect_left(folders, chans[k][0])
            stop = chans[k + 1][0] if k + 1 < len(chans) else len(b)
            if f < len(folders) and folders[f] < stop:
                mine = [{"slot": s["slot"], "to": names.get(s["uid"]), "on": s["on"], "db": s["db"]}
                        for s in folder_sends(b, folders[f])]
        out.append(mine)
    return out
