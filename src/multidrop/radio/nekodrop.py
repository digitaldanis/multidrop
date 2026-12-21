r"""nekodrop's Windows service as the AWDL radio, over its control pipe.

https://github.com/zheznanohana/nekodrop drives many built-in Wi-Fi cards on
Windows and provides `awdl0`. Its service listens on `\\.\pipe\nekodrop`,
open to the signed-in user: every client first gets the service's state as
one JSON line, then may send commands ({"do": "wake"} …). MultiDrop only
connects to a nekodrop the user has installed; it contains none of its code.

The service switches the radio off by itself after some idle time, so a
crashed MultiDrop never keeps the card.
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import sys

from multidrop.core import TransferError

from .base import Probe, Radio

log = logging.getLogger(__name__)

PIPE = r"\\.\pipe\nekodrop"
URL = "https://github.com/zheznanohana/nekodrop/releases/latest"
START_TIMEOUT = 45.0            # taking over the card and loading its firmware
OLD_ERROR = 5.0
MAX_LINE = 1 << 20


class NekodropRadio(Radio):
    name = "nekodrop"

    def __init__(self, talk=None):
        self._talk = talk or _talk      # tests: a fake service
        self._woke = False              # the radio was off before we asked for it

    def in_charge(self) -> bool:
        # In its "concurrent" mode the radio, and with it awdl0, is always up.
        return installed()

    async def _state(self, command: dict | None = None) -> dict:
        """The service's state; `command` is sent after reading it."""
        try:
            state = json.loads(await asyncio.wait_for(asyncio.to_thread(self._talk, command), 10))
        except TimeoutError:
            raise TransferError("nekodrop's service did not answer") from None
        except ValueError as e:
            raise TransferError(f"nekodrop's service answered something else: {e}") from None
        if not isinstance(state, dict):
            raise TransferError("nekodrop's service answered something else")
        return state

    async def probe(self) -> Probe:
        try:
            state = await self._state()
        except FileNotFoundError:
            from .cards import missing_radio
            return await asyncio.to_thread(missing_radio)
        except (OSError, TransferError) as e:
            return Probe(installed=True, say=f"nekodrop: {e}")
        say = ""
        if not state.get("hardwareId"):
            say = "nekodrop found no Wi-Fi card it can use for AirDrop."
        elif state.get("mode") == "off":
            say = "AirDrop is switched off in nekodrop. Choose “On demand” or “Concurrent” there."
        return Probe(installed=True, ready=not say, say=say, card=str(state.get("card") or ""),
                     keeps_wifi=state.get("effectiveMode") == "concurrent",
                     details={k: state.get(k) for k in (
                         "radio", "mode", "effectiveMode", "channel", "hardwareId", "detail")})

    async def start(self, seconds: int) -> None:
        try:
            before = await self._state()
            self._woke = before.get("radio") != "on"
            if self._woke:
                # "client-open" ends the pause nekodrop makes after its own app quits.
                await self._state({"do": "client-open"})
                await self._state({"do": "wake", "retry": True})
            clock = asyncio.get_running_loop().time
            woken = clock()
            while (state := await self._state()).get("radio") != "on":
                # An error from before takes a moment to go away.
                if state.get("radio") == "error" and (
                        before.get("radio") != "error" or clock() - woken > OLD_ERROR):
                    raise TransferError(f"nekodrop: {state.get('detail') or 'the radio failed'}")
                if clock() - woken > START_TIMEOUT:
                    raise TransferError("nekodrop's radio did not come up in time")
                await asyncio.sleep(0.5)
        except OSError as e:
            raise TransferError(f"nekodrop: {e}") from e

    async def stop(self) -> None:
        if not self._woke:
            return                      # it was on before: not ours to switch off
        self._woke = False
        try:
            # In concurrent mode the same radio carries the normal Wi-Fi.
            if (await self._state()).get("effectiveMode") != "concurrent":
                await self._state({"do": "stop"})
        except (OSError, TransferError) as e:
            log.warning("nekodrop: %s", e)

    async def alive(self) -> bool:
        try:
            return (await self._state({"do": "touch"})).get("radio") == "on"
        except (OSError, TransferError) as e:
            log.debug("nekodrop: %s", e)
            return False


def installed() -> bool:
    """Is the service there? Lists the pipes instead of connecting."""
    try:
        return "nekodrop" in os.listdir("\\\\.\\pipe\\")
    except OSError:
        return False


def _talk(command: dict | None) -> bytes:
    """One connection: read the state line, then send the command (blocking)."""
    with _open_pipe() as pipe:
        line = bytearray()
        while not line.endswith(b"\n"):
            chunk = pipe.read(65536)
            if not chunk or len(line) > MAX_LINE:
                raise TransferError("nekodrop's service closed the connection")
            line += chunk
            if (end := line.find(b"\n")) >= 0:
                del line[end + 1:]
        if command is not None:
            pipe.write(json.dumps(command).encode() + b"\n")
            os.fsync(pipe.fileno())     # until the service has read it
    return bytes(line)


if sys.platform == "win32":
    import ctypes
    from ctypes import wintypes

    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    _kernel32.CreateFileW.restype = wintypes.HANDLE
    _kernel32.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.LPVOID, wintypes.DWORD, wintypes.DWORD,
                                      wintypes.HANDLE]
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.LocalFree.argtypes = [wintypes.HLOCAL]
    _kernel32.WaitNamedPipeW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD]
    _advapi32.GetSecurityInfo.argtypes = [
        wintypes.HANDLE, ctypes.c_int, wintypes.DWORD, ctypes.POINTER(wintypes.LPVOID),
        wintypes.LPVOID, wintypes.LPVOID, wintypes.LPVOID, ctypes.POINTER(wintypes.HLOCAL)]
    _advapi32.IsWellKnownSid.argtypes = [wintypes.LPVOID, ctypes.c_int]

    _GENERIC_READ_WRITE = 0xC0000000
    _OPEN_EXISTING = 3
    # The server may identify us but not act as us.
    _SQOS_IDENTIFICATION = 0x00100000 | 0x00010000
    _ERROR_PIPE_BUSY = 231
    _SE_KERNEL_OBJECT, _OWNER = 6, 1
    _LOCAL_SYSTEM, _ADMINISTRATORS = 22, 26     # WELL_KNOWN_SID_TYPE

    def _open_pipe(path: str = PIPE):
        """The pipe as an unbuffered file; FileNotFoundError without a service."""
        handle = _create(path)
        if handle == wintypes.HANDLE(-1).value and ctypes.get_last_error() == _ERROR_PIPE_BUSY:
            _kernel32.WaitNamedPipeW(path, 2000)
            handle = _create(path)
        if handle == wintypes.HANDLE(-1).value:
            raise ctypes.WinError(ctypes.get_last_error())
        if not _owned_by_system(handle):
            _kernel32.CloseHandle(handle)
            raise PermissionError(f"{path} does not belong to a Windows service")
        import msvcrt
        return os.fdopen(msvcrt.open_osfhandle(handle, os.O_RDWR | os.O_BINARY), "r+b",
                         buffering=0)

    def _create(path: str) -> int:
        return _kernel32.CreateFileW(path, _GENERIC_READ_WRITE, 0, None, _OPEN_EXISTING,
                                     _SQOS_IDENTIFICATION, None)

    def _owned_by_system(handle: int) -> bool:
        """Any user can create a pipe of this name while the service is not
        running; only the system and administrators own the real one."""
        owner, descriptor = wintypes.LPVOID(), wintypes.HLOCAL()
        if _advapi32.GetSecurityInfo(handle, _SE_KERNEL_OBJECT, _OWNER, ctypes.byref(owner),
                                     None, None, None, ctypes.byref(descriptor)):
            return False
        try:
            return any(_advapi32.IsWellKnownSid(owner, kind)
                       for kind in (_LOCAL_SYSTEM, _ADMINISTRATORS))
        finally:
            _kernel32.LocalFree(descriptor)
else:
    def _open_pipe(path: str = PIPE):
        raise FileNotFoundError(path)


__all__ = ["NekodropRadio", "installed"]
