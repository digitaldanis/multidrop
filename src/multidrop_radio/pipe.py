r"""MultiDrop and the service talk over `\\.\pipe\MultiDropRadio`: one JSON
object per message, each answered by one.

    {"do": "status"}                                 {"ok": true, "state": "off", …}
    {"do": "start", "seconds": 600, "country": "DE"}  answered once AirDrop is on
    {"do": "stop"}                                   answered once Wi-Fi is back
    a failure                                        {"ok": false, "error": "…"}

AirDrop belongs to the connection that started it: when that ends, because
MultiDrop was closed or crashed, the card goes back.

Everybody signed in at the computer may connect, nobody from the network.
"""

from __future__ import annotations

import ctypes
import json
from ctypes import wintypes

PIPE = r"\\.\pipe\MultiDropRadio"
MAX_MESSAGE = 4096

# Read and write, but without the right to pretend to be the server
# (FILE_CREATE_PIPE_INSTANCE is part of GENERIC_WRITE).
_CLIENT_ACCESS = 0x0012019B
_SDDL = f"D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;{_CLIENT_ACCESS:#x};;;IU)"
_INVALID = wintypes.HANDLE(-1).value
_BUSY, _MORE_DATA, _CONNECTED, _NOT_FOUND = 231, 234, 535, 2


class Closed(OSError):
    """The other side is gone."""


def _dlls():
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    a = ctypes.WinDLL("advapi32", use_last_error=True)
    k.CreateNamedPipeW.restype = k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, wintypes.LPVOID,
                              wintypes.DWORD, wintypes.DWORD, wintypes.HANDLE]
    k.CreateNamedPipeW.argtypes = [wintypes.LPCWSTR] + [wintypes.DWORD] * 6 + [wintypes.LPVOID]
    k.ConnectNamedPipe.argtypes = [wintypes.HANDLE, wintypes.LPVOID]
    k.CloseHandle.argtypes = k.FlushFileBuffers.argtypes = [wintypes.HANDLE]
    k.LocalFree.argtypes = [wintypes.HLOCAL]
    k.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    k.SetNamedPipeHandleState.argtypes = [wintypes.HANDLE] + [wintypes.LPVOID] * 3
    for name in ("ReadFile", "WriteFile"):
        getattr(k, name).argtypes = [wintypes.HANDLE, wintypes.LPVOID, wintypes.DWORD,
                                     wintypes.LPVOID, wintypes.LPVOID]
    a.GetSecurityInfo.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(wintypes.LPVOID),
        wintypes.LPVOID, wintypes.LPVOID, wintypes.LPVOID, ctypes.POINTER(wintypes.HLOCAL)]
    a.IsWellKnownSid.argtypes = [wintypes.LPVOID, ctypes.c_int]
    return k, a


class Connection:
    def __init__(self, handle: int):
        self._k, _ = _dlls()
        self._handle = handle

    def receive(self) -> dict:
        """Waits for a message. Closed if there will be none, ValueError if it
        is not one of ours."""
        buffer, size = ctypes.create_string_buffer(MAX_MESSAGE), wintypes.DWORD()
        if not self._k.ReadFile(self._handle, buffer, MAX_MESSAGE, ctypes.byref(size), None):
            if ctypes.get_last_error() == _MORE_DATA:
                raise ValueError("the message is too long")
            raise Closed("the connection has ended")
        message = json.loads(buffer.raw[:size.value])
        if not isinstance(message, dict):
            raise ValueError("expected an object")
        return message

    def send(self, message: dict) -> None:
        data, size = json.dumps(message).encode(), wintypes.DWORD()
        if not self._k.WriteFile(self._handle, data, len(data), ctypes.byref(size), None):
            raise Closed("the connection has ended")

    def ask(self, message: dict) -> dict:
        self.send(message)
        return self.receive()

    def close(self) -> None:
        if self._handle is not None:
            handle, self._handle = self._handle, None
            self._k.CloseHandle(handle)


class Door:
    """The service's side: accept() gives one Connection after the other."""

    def __init__(self, path: str = PIPE):
        self._path = path
        self._k, a = _dlls()
        self._security = (ctypes.c_void_p * 3)()        # SECURITY_ATTRIBUTES
        descriptor = ctypes.c_void_p()
        if not a.ConvertStringSecurityDescriptorToSecurityDescriptorW(
                wintypes.LPCWSTR(_SDDL), 1, ctypes.byref(descriptor), None):
            raise ctypes.WinError(ctypes.get_last_error())
        self._security[0], self._security[1] = ctypes.sizeof(self._security), descriptor.value
        self._next = self._instance(first=True)         # fails if somebody was faster

    def _instance(self, first: bool = False) -> int:
        duplex, first_only, message, no_network = 0x3, 0x00080000, 0x4 | 0x2, 0x8
        handle = self._k.CreateNamedPipeW(
            self._path, duplex | (first_only if first else 0), message | no_network, 255,
            MAX_MESSAGE, MAX_MESSAGE, 0, ctypes.byref(self._security))
        if handle == _INVALID:
            raise ctypes.WinError(ctypes.get_last_error())
        return handle

    def accept(self) -> Connection:
        while True:
            handle = self._next
            connected = self._k.ConnectNamedPipe(handle, None) \
                or ctypes.get_last_error() == _CONNECTED
            # The next one is there before this one can go, so the name stays ours.
            self._next = self._instance()
            if connected:
                return Connection(handle)
            self._k.CloseHandle(handle)


def connect(path: str = PIPE, any_owner: bool = False) -> Connection:
    """To the service; FileNotFoundError if it does not run. Any program could
    open a pipe of this name, so its owner has to be the system."""
    k, a = _dlls()
    identify_only = 0x00100000 | 0x00010000     # the server cannot act in our name
    for _ in range(5):
        handle = k.CreateFileW(path, _CLIENT_ACCESS, 0, None, 3, identify_only, None)
        if handle != _INVALID:
            break
        if ctypes.get_last_error() != _BUSY:
            raise ctypes.WinError(ctypes.get_last_error())
        k.WaitNamedPipeW(path, 1000)
    else:
        raise TimeoutError("the radio service is busy")
    if not (any_owner or _of_the_system(k, a, handle)):
        k.CloseHandle(handle)
        raise PermissionError(f"{path} does not belong to a Windows service")
    mode = wintypes.DWORD(0x2)                  # whole messages
    k.SetNamedPipeHandleState(handle, ctypes.byref(mode), None, None)
    return Connection(handle)


def _of_the_system(k, a, handle: int) -> bool:
    owner, descriptor = wintypes.LPVOID(), wintypes.HLOCAL()
    if a.GetSecurityInfo(handle, 6, 1, ctypes.byref(owner), None, None, None,
                         ctypes.byref(descriptor)):
        return False
    try:
        return any(a.IsWellKnownSid(owner, kind) for kind in (22, 26))   # SYSTEM, Administrators
    finally:
        k.LocalFree(descriptor)


__all__ = ["Closed", "Connection", "Door", "PIPE", "connect"]
