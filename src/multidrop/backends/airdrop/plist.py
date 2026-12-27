"""Property lists from strangers.

In a binary plist every value has a number, and a table says where each one
starts. Nothing keeps a thousand numbers from starting at the same long text,
and plistlib reads it again for each of them: 280 kB become 2 GB. Real plists
never do that, so one whose values share bytes is refused before it is read.
"""

from __future__ import annotations

import plistlib
import struct


def _end(raw: bytes, start: int, ref_size: int) -> int:
    """Where the value that starts at `start` ends."""
    kind, count = raw[start] & 0xF0, raw[start] & 0x0F
    if kind == 0x00:                                # null, false, true
        return start + 1
    if kind in (0x10, 0x20):                        # integer, real
        return start + 1 + (1 << count)
    if kind == 0x30:                                # date
        return start + 9
    if kind == 0x80:                                # UID
        return start + 2 + count
    start += 1
    if count == 0x0F:                               # the length is an integer of its own
        size = 1 << (raw[start] & 0x0F)
        count = int.from_bytes(raw[start + 1:start + 1 + size], "big")
        start += 1 + size
    width = {0x40: 1, 0x50: 1, 0x60: 2, 0xA0: ref_size, 0xD0: 2 * ref_size}.get(kind)
    if width is None:
        raise ValueError(f"unknown kind of value {kind:#x}")
    return start + count * width


def _check(raw: bytes) -> None:
    offset_size, ref_size, count, _, table = struct.unpack(">6xBBQQQ", raw[-32:])
    if not offset_size or count * offset_size > len(raw) - 32 - table:
        raise ValueError("broken table of values")
    starts = sorted(int.from_bytes(raw[i:i + offset_size], "big")
                    for i in range(table, table + count * offset_size, offset_size))
    for start, following in zip(starts, [*starts[1:], table], strict=True):
        if _end(raw, start, ref_size) > following:
            raise ValueError("values share bytes")


def loads(raw: bytes) -> dict:
    """The dictionary in `raw`. Raises an exception of some kind if there is none."""
    raw = bytes(raw)
    if raw.startswith(b"bplist"):
        _check(raw)
    data = plistlib.loads(raw)
    if not isinstance(data, dict):
        raise ValueError("not a dictionary")
    return data


def text(value) -> str:
    """`value` if it is text, else "". Never str(): lists inside lists that use
    each other twice are tiny in a plist and endless when written out."""
    return value if isinstance(value, str) else ""


__all__ = ["loads", "text"]
