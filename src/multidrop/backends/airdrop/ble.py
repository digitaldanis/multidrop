"""BLE AirDrop advertisement that wakes nearby Apple receivers before sending.

iPhones (and Macs) only publish `_airdrop._tcp` on AWDL once they see a
sender's Apple Continuity "AirDrop" advertisement (omdrop measured ~1 s
after it appears). Without it a Linux sender usually finds nobody; opendrop
has no BLE part, which is why Apple receivers rarely show up there.

On air: manufacturer data, company 0x004C (Apple), value = Continuity TLV
type 0x05, length 18. Two body shapes are known:

* "os26" (current Apple devices, observed by omdrop):
  40 <3 tag bytes> 00 00 00 00 03 <4 x 2-byte hashes> 00
* "published" (Celosia & Cunche, "Discontinued Privacy", PETS 2020):
  00 x 8, 01, <4 x 2-byte hashes>, 00

The hashes are truncated SHA-256 of the sender's Apple ID, phone number and
e-mail addresses. We have no Apple identity, so they are zero: that matches
no contact, which a receiver set to "Everyone" accepts ("Contacts Only"
cannot work). The tag is random; Apple devices change it with their address.

Phones listen for a few milliseconds at a time, so what counts is how often we
send: every 100 ms (INTERVAL_MS), as Owly does (docs/SPEC.md BLE-5). BlueZ takes
that wish from 5.77 on; before, it is ignored without a word and Linux sends
every 1.28 s, which a phone can miss for a while.

Own implementation from these published facts (omdrop-awdl's
ble-airdrop-adv.py is GPL-2.0-only and is not used). Linux: through BlueZ
over D-Bus (ble_bluez.py). Windows: through the system's Bluetooth LE
publisher (ble_win.py). Both run as a normal user and never touch adapter
settings.
"""


from __future__ import annotations

import secrets
import sys

APPLE = 0x004C
AIRDROP_TLV = 0x05
SHAPES = ("os26", "published")
INTERVAL_MS = 100


def payload(shape: str = "os26", hashes: bytes = bytes(8), tag: bytes = bytes(3)) -> bytes:
    """Manufacturer data value (without the company id)."""
    if len(hashes) != 8 or len(tag) != 3:
        raise ValueError("hashes: 8 bytes, tag: 3 bytes")
    if shape == "os26":
        body = b"\x40" + tag + bytes(4) + b"\x03" + hashes + b"\x00"
    elif shape == "published":
        body = bytes(8) + b"\x01" + hashes + b"\x00"
    else:
        raise ValueError(f"unknown shape {shape!r}, one of {SHAPES}")
    return bytes([AIRDROP_TLV, len(body)]) + body


if sys.platform == "win32":
    from .ble_win import BleError, WinAdvertiser

    def advertiser(shape: str = "published", connectable: bool = False) -> WinAdvertiser:
        # The form both Windows AWDL programs woke iPhones with: random hashes
        # (winawdl scripts/airdrop-beacon.ps1, mtdrop app/Mtdrop.App/BleWake.cs).
        return WinAdvertiser(APPLE, payload(shape, hashes=secrets.token_bytes(8)))
else:
    from multidrop.backends.quickshare.ble import BleAdvertiser, BleError

    def advertiser(shape: str = "os26", connectable: bool = False) -> BleAdvertiser:
        from .ble_bluez import advertisement
        return advertisement(APPLE, payload(shape, tag=secrets.token_bytes(3)), connectable,
                             INTERVAL_MS)


__all__ = ["advertiser", "payload", "BleError", "SHAPES"]
