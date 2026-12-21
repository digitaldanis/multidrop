"""MultiDrop's side of the service: is it there, start it, talk to it.
Works without admin rights."""

from __future__ import annotations

import ctypes
import time
from ctypes import wintypes

from . import SERVICE
from .pipe import Connection, connect

START_TIMEOUT = 30.0
ALREADY_RUNNING = 1056
KEY = rf"SYSTEM\CurrentControlSet\Services\{SERVICE}"


def installed() -> bool:
    try:
        import winreg
        winreg.CloseKey(winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, KEY))
    except (ImportError, OSError):
        return False
    return True


def reach() -> Connection:
    """A connection to the service, which is started if it is not running."""
    end = time.monotonic() + START_TIMEOUT
    while True:
        try:
            return connect()
        except FileNotFoundError:
            if time.monotonic() > end:
                raise TimeoutError("MultiDrop's AirDrop radio did not start") from None
        _start()                # again: it may have been about to end by itself
        time.sleep(0.3)


def _start() -> None:
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.OpenSCManagerW.restype = advapi32.OpenServiceW.restype = wintypes.HANDLE
    advapi32.OpenSCManagerW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.DWORD]
    advapi32.OpenServiceW.argtypes = [wintypes.HANDLE, wintypes.LPCWSTR, wintypes.DWORD]
    advapi32.StartServiceW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPVOID]
    advapi32.CloseServiceHandle.argtypes = [wintypes.HANDLE]
    manager = advapi32.OpenSCManagerW(None, None, 0x1)              # connect
    service = advapi32.OpenServiceW(manager, SERVICE, 0x10) if manager else None    # start
    error = ctypes.get_last_error()
    if service:
        error = 0 if advapi32.StartServiceW(service, 0, None) else ctypes.get_last_error()
        advapi32.CloseServiceHandle(service)
    if manager:
        advapi32.CloseServiceHandle(manager)
    if error not in (0, ALREADY_RUNNING):
        raise ctypes.WinError(error)


def country() -> str:
    """The country Windows is set to, "00" if it says something else."""
    kernel32 = ctypes.WinDLL("kernel32")
    name = ctypes.create_unicode_buffer(16)
    kernel32.GetUserDefaultGeoName(name, len(name))
    text = name.value.upper()
    return text if len(text) == 2 and text.isascii() and text.isalpha() else "00"


__all__ = ["country", "installed", "reach"]
