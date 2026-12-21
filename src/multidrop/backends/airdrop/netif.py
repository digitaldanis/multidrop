"""The AWDL interface (awdl0) as the operating system shows it.

Linux: OWL's tap device, found by name, with a MAC in /sys.

Windows: a Wintun adapter that an AWDL radio program creates while it runs
(see docs/WINDOWS-AIRDROP.md). Three things differ there:

* the name is the adapter's friendly name; ifaddr's `name` is a GUID and its
  `nice_name` the adapter's description (e.g. the Wintun driver's): the
  friendly name only appears on each address, as `IP.nice_name`
  (ifaddr 0.2.0 `_win32.py`: nice_name=Description, FriendlyName per IP),
* an IPv6 scope is the interface index ("fe80::1%23"), names are not accepted,
* Wintun carries IP packets only, so the adapter has no MAC. AWDL peers
  address each other by fe80:: + the EUI-64 of the AWDL MAC, so the MAC is
  read back out of that address. Windows adds a second link-local address
  with a random identifier, which no peer can answer: it is never used.
"""

from __future__ import annotations

import ipaddress
import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class Interface:
    name: str
    index: int
    address: str          # fe80::… without scope
    scope: str            # what goes after "%": the name, on Windows the index
    mac: str              # 12 hex digits, "" if unknown

    @property
    def scoped(self) -> str:
        return f"{self.address}%{self.scope}" if self.scope else self.address


def mac_from_link_local(address: str) -> str:
    """MAC (12 hex digits) from an EUI-64 link-local address, "" if it is not one."""
    try:
        ip = ipaddress.IPv6Address(address.split("%")[0])
    except ValueError:
        return ""
    raw = ip.packed
    if raw[:8] != bytes.fromhex("fe80000000000000") or raw[11:13] != b"\xff\xfe":
        return ""
    mac = bytes([raw[8] ^ 0x02]) + raw[9:11] + raw[13:16]
    return mac.hex()


def _link_locals(adapter) -> list[str]:
    return [ip.ip[0].split("%")[0] for ip in adapter.ips
            if isinstance(ip.ip, tuple) and ip.ip[0].lower().startswith("fe80:")]


def pick(adapters, name: str, windows: bool | None = None) -> Interface | None:
    """The interface called `name` among ifaddr adapters, None if it is not there
    or has no link-local address yet."""
    windows = sys.platform == "win32" if windows is None else windows
    for adapter in adapters:
        names = {adapter.name}
        if windows:                     # the friendly name sits on the addresses
            names |= {getattr(ip, "nice_name", None) for ip in adapter.ips}
        if name not in names:
            continue
        addresses = _link_locals(adapter)
        if not addresses:
            return None
        # Prefer the MAC-derived address: it is the one peers answer.
        addresses.sort(key=lambda a: not mac_from_link_local(a))
        address = addresses[0]
        index = int(getattr(adapter, "index", 0) or 0)
        mac = mac_from_link_local(address)
        if not windows:
            sysfs = Path(f"/sys/class/net/{name}/address")
            if sysfs.exists():
                mac = sysfs.read_text().strip().replace(":", "")
        return Interface(name, index, address, str(index) if windows else name, mac)
    return None


def find(name: str) -> Interface | None:
    import ifaddr
    return pick(ifaddr.get_adapters(), name)


def mac(name: str) -> str:
    """The interface's MAC as 12 hex digits, "" if unknown."""
    sysfs = Path(f"/sys/class/net/{name}/address")
    if sysfs.exists():
        return sysfs.read_text().strip().replace(":", "")
    found = find(name)
    return found.mac if found else ""


__all__ = ["Interface", "find", "mac", "mac_from_link_local", "pick"]
