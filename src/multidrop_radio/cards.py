"""The Wi-Fi cards our radio can drive, and which one is in this computer.
Reading only; needs no admin rights, so MultiDrop itself uses it as well."""

from __future__ import annotations

import ctypes
import sys
import uuid
from pathlib import Path

from .session import Card

CHIPS = {"DEV_7961": "mt7921", "DEV_7925": "mt7925"}
VENDOR = "VEN_14C3"
DRIVER_FILE = "multidrop_card.dll"
NET_CLASS = r"SYSTEM\CurrentControlSet\Control\Class"

_PRESENT, _BY_ENUMERATOR = 0x100, 0x1
_STARTED, _HAS_PROBLEM = 0x8, 0x400
_DRIVER_PROPERTY = uuid.UUID("a8b865dd-2e3d-4094-ad97-e593a70c75d6")
_VERSION, _INF, _PROVIDER = 3, 5, 9
_NAME_PROPERTY = uuid.UUID("a45c254e-df1c-4efd-8020-67d146a850e0")
_DESCRIPTION = 2


class _Key(ctypes.Structure):
    _fields_ = [("format", ctypes.c_ubyte * 16), ("id", ctypes.c_uint32)]


def chip_of(instance: str) -> str:
    """The chip's name for a PCI device instance, "" if we cannot drive it."""
    parts = instance.upper().split("\\")
    if len(parts) != 3 or parts[0] != "PCI":
        return ""
    ids = parts[1].split("&")
    return next((chip for device, chip in CHIPS.items() if device in ids), "") \
        if VENDOR in ids else ""


def _property(cfgmgr, device, format_id: uuid.UUID, number: int) -> str:
    key = _Key.from_buffer_copy(format_id.bytes_le + number.to_bytes(4, "little"))
    kind, size = ctypes.c_uint32(), ctypes.c_uint32(0)
    cfgmgr.CM_Get_DevNode_PropertyW(device, ctypes.byref(key), ctypes.byref(kind), None,
                                    ctypes.byref(size), 0)
    if not size.value:
        return ""
    text = ctypes.create_unicode_buffer(size.value // 2 + 1)
    if cfgmgr.CM_Get_DevNode_PropertyW(device, ctypes.byref(key), ctypes.byref(kind), text,
                                       ctypes.byref(size), 0):
        return ""
    return text.value


def find_card() -> Card | None:
    """The first card we can drive, with the driver it runs on right now."""
    if sys.platform != "win32":
        return None
    cfgmgr = ctypes.WinDLL("cfgmgr32")
    size = ctypes.c_uint32()
    flags = _PRESENT | _BY_ENUMERATOR
    if cfgmgr.CM_Get_Device_ID_List_SizeW(ctypes.byref(size), "PCI", flags):
        return None
    ids = ctypes.create_unicode_buffer(size.value + 1)
    if cfgmgr.CM_Get_Device_ID_ListW("PCI", ids, size, flags):
        return None
    for instance in ctypes.wstring_at(ids, size.value).split("\0"):
        chip = chip_of(instance)
        device = ctypes.c_uint32()
        if not chip or cfgmgr.CM_Locate_DevNodeW(ctypes.byref(device), instance, 0):
            continue
        status, problem = ctypes.c_uint32(), ctypes.c_uint32()
        failed = cfgmgr.CM_Get_DevNode_Status(ctypes.byref(status), ctypes.byref(problem),
                                              device, 0)
        return Card(
            instance, chip,
            name=_property(cfgmgr, device, _NAME_PROPERTY, _DESCRIPTION),
            provider=_property(cfgmgr, device, _DRIVER_PROPERTY, _PROVIDER),
            inf=_property(cfgmgr, device, _DRIVER_PROPERTY, _INF),
            version=_property(cfgmgr, device, _DRIVER_PROPERTY, _VERSION),
            started=not failed and bool(status.value & _STARTED)
            and not status.value & _HAS_PROBLEM,
            problem=problem.value)
    return None


def adapter_guid(card: Card) -> str:
    """The GUID of the network adapter Windows made for the card, "" if none."""
    import winreg
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                            rf"SYSTEM\CurrentControlSet\Enum\{card.id}") as key:
            driver = winreg.QueryValueEx(key, "Driver")[0]          # {class}\0007
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"{NET_CLASS}\{driver}") as key:
            return winreg.QueryValueEx(key, "NetCfgInstanceId")[0]
    except OSError:
        return ""


def our_packages(inf_dir: Path) -> list[str]:
    """Our driver's names in Windows' driver store. Windows keeps a copy of
    every added INF as oem<number>.inf, whatever language it speaks."""
    needle = DRIVER_FILE.encode()
    found = []
    for path in sorted(inf_dir.glob("oem*.inf")):
        try:
            data = path.read_bytes()
        except OSError:
            continue
        if needle in data.replace(b"\0", b"").lower():      # UTF-16 or plain
            found.append(path.name)
    return found


__all__ = ["CHIPS", "DRIVER_FILE", "adapter_guid", "chip_of", "find_card", "our_packages"]
