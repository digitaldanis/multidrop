"""MultiDropRadio.exe, the Windows service.

It starts with Windows only to see whether a card has to be given back, and
ends by itself when nobody needs it: a program that is not there cannot do
harm. MultiDrop may start it (setup.ps1 gives signed-in users that right).

    MultiDropRadio.exe                run by Windows' service manager
    MultiDropRadio.exe --give-back    turn Wi-Fi back on now (needs admin rights)
    MultiDropRadio.exe --check        what it finds on this computer
"""

from __future__ import annotations

import ctypes
import sys
import threading
import time
from collections.abc import Callable
from ctypes import wintypes
from pathlib import Path

from . import SERVICE
from .pipe import Closed, Door
from .session import Refused, Session, give_back

IDLE_SECONDS = 60


class Server:
    """Answers MultiDrop's requests; see pipe.py for the messages."""

    def __init__(self, session: Session, door: Door, log: Callable[[str], None]):
        self.session, self.door, self.log = session, door, log
        self._lock = threading.Lock()
        self._connections = 0
        self._idle_since = time.monotonic()

    def run_in_background(self) -> None:
        threading.Thread(target=self._accept, name="door", daemon=True).start()

    def idle(self) -> bool:
        with self._lock:
            return not self._connections and self.session.state == "off" \
                and time.monotonic() - self._idle_since > IDLE_SECONDS

    def _count(self, change: int) -> None:
        with self._lock:
            self._connections += change
            self._idle_since = time.monotonic()

    def _accept(self) -> None:
        while True:
            try:
                connection = self.door.accept()
            except OSError as e:
                self.log(f"pipe: {e}")
                time.sleep(1)
                continue
            self._count(1)
            threading.Thread(target=self._talk, args=(connection,), daemon=True).start()

    def _talk(self, connection) -> None:
        ours = False                    # did this connection turn AirDrop on?
        try:
            while True:
                request = connection.receive()
                do = request.get("do")
                try:
                    if do == "start":
                        self.session.start(request.get("seconds"), str(request.get("country")))
                        ours = True
                    elif do == "stop":
                        if ours:
                            self.session.stop()
                            ours = False
                    elif do != "status":
                        raise Refused("unknown request")
                    connection.send({"ok": True, **self.session.status()})
                except Refused as e:
                    connection.send({"ok": False, "error": str(e)})
        except Closed:
            pass
        except (ValueError, TypeError) as e:
            self.log(f"a message that makes no sense: {e}")
        finally:
            if ours:
                self.session.stop()
            connection.close()
            self._count(-1)


# -- Windows' service manager ---------------------------------------------------

_STOPPED, _START_PENDING, _STOP_PENDING, _RUNNING = 1, 2, 3, 4
_STOP, _INTERROGATE, _SHUTDOWN, _POWER, _PRESHUTDOWN = 1, 4, 5, 13, 15
_ACCEPT = 0x1 | 0x4 | 0x40              # stop, shutdown, power events
_SUSPEND = 4                            # PBT_APMSUSPEND


class _Status(ctypes.Structure):
    _fields_ = [(name, ctypes.c_uint32) for name in (
        "type", "state", "accepted", "exit", "specific", "checkpoint", "wait")]


def run_as_service(work: Callable[[threading.Event, Callable[[int], None]], None],
                   on_shutdown: Callable[[], None], on_suspend: Callable[[], None]) -> int:
    """Hand this process to the service manager and call work() from there.
    Returns Windows' error code, 1063 if nobody started us as a service."""
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    advapi32.RegisterServiceCtrlHandlerExW.restype = wintypes.HANDLE
    advapi32.SetServiceStatus.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
    main_type = ctypes.WINFUNCTYPE(None, wintypes.DWORD, ctypes.c_void_p)
    handler_type = ctypes.WINFUNCTYPE(wintypes.DWORD, wintypes.DWORD, wintypes.DWORD,
                                      ctypes.c_void_p, ctypes.c_void_p)
    stop = threading.Event()
    status = _Status(type=0x10)
    handle = None

    def tell(state: int) -> None:
        status.state = state
        status.accepted = _ACCEPT if state == _RUNNING else 0
        pending = state in (_START_PENDING, _STOP_PENDING)
        status.checkpoint = status.checkpoint + 1 if pending else 0
        status.wait = 180_000 if pending else 0         # giving the card back takes a while
        advapi32.SetServiceStatus(handle, ctypes.byref(status))

    @handler_type
    def control(what, event, _data, _context):
        if what == _SHUTDOWN:
            on_shutdown()
        if what in (_STOP, _SHUTDOWN):
            tell(_STOP_PENDING)
            stop.set()
        elif what == _POWER and event == _SUSPEND:
            on_suspend()
        elif what != _INTERROGATE:
            return 120                  # ERROR_CALL_NOT_IMPLEMENTED
        return 0

    @main_type
    def main(_argc, _argv):
        nonlocal handle
        handle = advapi32.RegisterServiceCtrlHandlerExW(wintypes.LPCWSTR(SERVICE), control, None)
        tell(_START_PENDING)
        try:
            work(stop, tell)
        except BaseException:
            status.exit = 1066          # ERROR_SERVICE_SPECIFIC_ERROR
            status.specific = 1
            raise
        finally:
            tell(_STOPPED)

    class Entry(ctypes.Structure):
        _fields_ = [("name", wintypes.LPCWSTR), ("main", main_type)]

    table = (Entry * 2)(Entry(SERVICE, main), Entry(None, main_type()))
    if not advapi32.StartServiceCtrlDispatcherW(table):
        return ctypes.get_last_error()
    return 0


def _windows(echo: bool = False):
    from .system import Windows
    folder = Path(sys.executable).parent if getattr(sys, "frozen", False) else Path.cwd()
    return Windows(folder, folder / "data", echo)


def _serve() -> int:
    system = _windows()
    session = Session(system)

    def work(stop: threading.Event, tell) -> None:
        try:
            session.recover()
            server = Server(session, Door(), system.log)
            server.run_in_background()
            tell(_RUNNING)
            while not stop.wait(5) and not server.idle():
                pass
            session.close()
        except Exception as e:
            system.log(f"the service failed: {type(e).__name__}: {e}")
            raise

    return run_as_service(work, session.leave_for_shutdown,
                          lambda: threading.Thread(target=session.stop, daemon=True).start())


def _check() -> int:
    from .cards import find_card
    from .wlan import wlan
    system = _windows()
    card = find_card()
    print("card:", card or "none that our radio can drive")
    print("missing files:", ", ".join(system.missing_files()) or "none")
    print("memory:", system.memory_problem() or "ok")
    print("our driver in Windows:", ", ".join(system.our_packages()) or "no")
    try:
        with wlan():
            print("Windows' Wi-Fi service: ok")
    except OSError as e:
        print("Windows' Wi-Fi service:", e)
    return 0


def main() -> int:
    if sys.stdout is not None:
        sys.stdout.reconfigure(errors="backslashreplace")       # names in any language
    args = sys.argv[1:]
    if args == ["--give-back"]:
        system = _windows(echo=True)
        if not system.is_taken() and not system.our_packages():
            system.disarm_watchdog()        # it would ask every five minutes
            return 0
        return 0 if give_back(system) else 1
    if args == ["--check"]:
        return _check()
    if args:
        print(__doc__)
        return 2
    code = _serve()
    if code == 1063:
        print(__doc__)
    return code


__all__ = ["Server", "main", "run_as_service"]
