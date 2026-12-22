"""Windows' own Wi-Fi: the saved networks of a card and connecting to one.

Windows keeps saved networks per network adapter, and the card becomes a new
adapter every time its driver returns (mtdrop, F-025). So they are read before
and added again afterwards. Passwords are read as Windows stores them,
encrypted for this computer, never as plain text.
"""

from __future__ import annotations

import ctypes
import uuid
from contextlib import contextmanager
from ctypes import wintypes

GROUP_POLICY, PER_USER = 1, 2       # flags of networks we cannot add again
CONNECTED = 1                       # wlan_interface_state_connected
CURRENT_CONNECTION = 7              # wlan_intf_opcode_current_connection


class GUID(ctypes.Structure):
    _fields_ = [("bytes", ctypes.c_ubyte * 16)]

    @classmethod
    def of(cls, text: str) -> GUID:
        return cls.from_buffer_copy(uuid.UUID(text).bytes_le)


class _Interface(ctypes.Structure):
    _fields_ = [("guid", GUID), ("description", wintypes.WCHAR * 256), ("state", wintypes.DWORD)]


class _Profile(ctypes.Structure):
    _fields_ = [("name", wintypes.WCHAR * 256), ("flags", wintypes.DWORD)]


class _Connection(ctypes.Structure):    # the start of WLAN_CONNECTION_ATTRIBUTES
    _fields_ = [("state", wintypes.DWORD), ("mode", wintypes.DWORD),
                ("profile", wintypes.WCHAR * 256)]


class _ConnectTo(ctypes.Structure):     # WLAN_CONNECTION_PARAMETERS
    _fields_ = [("mode", ctypes.c_int), ("profile", wintypes.LPCWSTR), ("ssid", ctypes.c_void_p),
                ("bssids", ctypes.c_void_p), ("bss_type", ctypes.c_int),
                ("flags", wintypes.DWORD)]


def _entries(pointer: ctypes.c_void_p, kind: type) -> list:
    """The items of a WLAN_*_INFO_LIST: a count, an index, then the array."""
    count = wintypes.DWORD.from_address(pointer.value).value
    return [kind.from_buffer_copy(ctypes.string_at(pointer.value + 8 + i * ctypes.sizeof(kind),
                                                   ctypes.sizeof(kind))) for i in range(count)]


class Wlan:
    """One connection to the WLAN service. `guid` is the adapter's."""

    def __init__(self, dll, handle: wintypes.HANDLE):
        self._dll, self._handle = dll, handle

    def _call(self, name: str, *args) -> int:
        function = getattr(self._dll, name)
        function.restype = wintypes.DWORD
        return function(self._handle, *args)

    def _check(self, name: str, *args) -> None:
        if code := self._call(name, *args):
            raise ctypes.WinError(code)

    @contextmanager
    def _memory(self):
        pointer = ctypes.c_void_p()
        try:
            yield pointer
        finally:
            if pointer:
                self._dll.WlanFreeMemory(pointer)

    def state(self, guid: str) -> int | None:
        """The adapter's state, None if the WLAN service does not know it."""
        with self._memory() as found:
            self._check("WlanEnumInterfaces", None, ctypes.byref(found))
            wanted = bytes(GUID.of(guid).bytes)
            return next((i.state for i in _entries(found, _Interface)
                         if bytes(i.guid.bytes) == wanted), None)

    def networks(self, guid: str) -> list[tuple[str, int]]:
        """Names and flags, most preferred first."""
        with self._memory() as found:
            self._check("WlanGetProfileList", ctypes.byref(GUID.of(guid)), None,
                        ctypes.byref(found))
            return [(p.name, p.flags) for p in _entries(found, _Profile)]

    def read(self, guid: str, name: str) -> str:
        """A saved network as XML, its password encrypted."""
        with self._memory() as xml:
            self._check("WlanGetProfile", ctypes.byref(GUID.of(guid)), wintypes.LPCWSTR(name),
                        None, ctypes.byref(xml), None, None)
            return ctypes.wstring_at(xml.value)

    def add(self, guid: str, xml: str) -> None:
        reason = wintypes.DWORD()
        self._check("WlanSetProfile", ctypes.byref(GUID.of(guid)), wintypes.DWORD(0),
                    wintypes.LPCWSTR(xml), None, wintypes.BOOL(True), None, ctypes.byref(reason))

    def connected_to(self, guid: str) -> str:
        """The network the adapter is on, "" if none."""
        if self.state(guid) != CONNECTED:
            return ""
        with self._memory() as data:
            size = wintypes.DWORD()
            self._check("WlanQueryInterface", ctypes.byref(GUID.of(guid)),
                        ctypes.c_int(CURRENT_CONNECTION), None, ctypes.byref(size),
                        ctypes.byref(data), None)
            return _Connection.from_buffer_copy(
                ctypes.string_at(data.value, ctypes.sizeof(_Connection))).profile

    def connect(self, guid: str, name: str) -> None:
        to = _ConnectTo(0, name, None, None, 1, 0)      # by saved network, infrastructure
        self._check("WlanConnect", ctypes.byref(GUID.of(guid)), ctypes.byref(to), None)


@contextmanager
def wlan():
    """OSError if the WLAN service does not run (or there is none)."""
    dll = ctypes.WinDLL("wlanapi")
    dll.WlanFreeMemory.argtypes = [ctypes.c_void_p]
    dll.WlanCloseHandle.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    version, handle = wintypes.DWORD(), wintypes.HANDLE()
    if code := dll.WlanOpenHandle(2, None, ctypes.byref(version), ctypes.byref(handle)):
        raise ctypes.WinError(code)
    try:
        yield Wlan(dll, handle)
    finally:
        dll.WlanCloseHandle(handle, None)


__all__ = ["GROUP_POLICY", "PER_USER", "Wlan", "wlan"]
