"""Property lists from strangers: small ones must not become huge."""

import datetime
import plistlib
import random
import struct
import time

import pytest

from multidrop.backends.airdrop import plist

BINARY = plistlib.FMT_BINARY


def crafted(texts: list[bytes], starts: list[int]) -> bytes:
    """{"Name": [...]} whose list has one value per entry in `starts`, each an
    offset into the encoded `texts`."""
    head, blob, count = b"bplist00", b"".join(texts), len(starts)
    values = [(b"\xd1" + struct.pack(">II", 1, 2)), b"\x54Name",
              b"\xaf\x12" + struct.pack(">I", count)
              + b"".join(struct.pack(">I", i + 3) for i in range(count))]
    offsets, at = [], len(head) + len(blob)
    for value in values:
        offsets.append(at)
        at += len(value)
    offsets += [len(head) + s for s in starts]
    return head + blob + b"".join(values) + b"".join(struct.pack(">I", o) for o in offsets) \
        + struct.pack(">6xBBQQQ", 4, 4, count + 3, 0, at)


def long_text(size: int) -> bytes:
    return b"\x5f\x12" + struct.pack(">I", size) + b"a" * size


def test_the_crafted_kind_is_a_plist():
    two = [long_text(20), long_text(20)]
    assert plist.loads(crafted(two, [0, 26])) == {"Name": ["a" * 20] * 2}


@pytest.mark.parametrize("starts", [[0] * 10_000, [0, 0], [0, 1]])
def test_values_that_share_bytes_are_refused(starts):
    raw = crafted([long_text(200_000)], starts)         # the first one: 2 GB of text
    begun = time.monotonic()
    with pytest.raises(ValueError, match="share bytes"):
        plist.loads(raw)
    assert time.monotonic() - begun < 2


def test_what_real_senders_use_still_works():
    shared = {"a": 1}
    data = {"text": "iPhone", "long": "x" * 70_000, "umlaut": "Zoë 👩‍👧" * 40, "data": bytes(300),
            "numbers": [0, 1, 255, 256, 65536, 2**40, 2**63, -1, 1.5], "yes": True, "no": False,
            "when": datetime.datetime(2026, 12, 27), "uid": plistlib.UID(5), "empty": [{}, [], "", b""],
            "Files": [{"FileName": f"IMG_{i}.HEIC", "FileSize": i, "same": shared}
                      for i in range(3000)]}
    assert plist.loads(plistlib.dumps(data, fmt=BINARY)) == data
    del data["uid"]
    assert plist.loads(plistlib.dumps(data, fmt=plistlib.FMT_XML)) == data


def test_broken_ones_only_raise():
    good = plistlib.dumps({"a": ["b", 1, b"c" * 40, {"d": "e" * 30}], "f": 1.5}, fmt=BINARY)
    chance = random.Random(39)
    for cut in range(len(good)):
        with pytest.raises(Exception):  # noqa: B017
            plist.loads(good[:cut])
    for _ in range(3000):
        raw = bytearray(good)
        for _ in range(chance.randint(1, 4)):
            raw[chance.randrange(8, len(raw))] = chance.randrange(256)
        try:
            data = plist.loads(raw)
        except Exception:       # which kind does not matter, both sides catch all
            continue
        assert isinstance(data, dict)
    with pytest.raises(ValueError, match="not a dictionary"):
        plist.loads(plistlib.dumps(["a"], fmt=BINARY))


def test_text_is_never_written_out():
    nested = ["x"]
    for _ in range(40):
        nested = [nested, nested]
    assert plist.text(nested) == plist.text(None) == plist.text(5) == ""
    assert plist.text("iPhone") == "iPhone"
