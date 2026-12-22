"""How Windows does each step of a session (the System of session.py)."""

from __future__ import annotations

import contextlib
import ctypes
import datetime
import json
import os
import subprocess
import sys
import threading
import time
from ctypes import wintypes
from pathlib import Path
from xml.sax.saxutils import escape

from . import cards, wlan
from .session import Card, Refused

FIRMWARE = {
    "mt7921": ("WIFI_MT7961_patch_mcu_1_2_hdr.bin", "WIFI_RAM_CODE_MT7961_1.bin"),
    "mt7922": ("WIFI_MT7922_patch_mcu_1_1_hdr.bin", "WIFI_RAM_CODE_MT7922_1.bin"),
    "mt7920": ("WIFI_MT7961_patch_mcu_1a_2_hdr.bin", "WIFI_RAM_CODE_MT7961_1a.bin"),
    "mt7925": ("WIFI_MT7925_PATCH_MCU_1_1_hdr.bin", "WIFI_RAM_CODE_MT7925_1_1.bin"),
}
FAMILY = {"mt7922": "mt7921", "mt7920": "mt7921"}       # same registers, other firmware
DRIVER = ("driver/multidrop_card.inf", "driver/multidrop_card.cat", f"driver/{cards.DRIVER_FILE}")
PROGRAMS = ("multidrop-radio.exe", "multidrop-awdl.exe", "wintun.dll")
TASK = "MultiDrop Wi-Fi watchdog"
ADAPTER = "awdl0"
MAX_LOG = 1 << 20
LOCK_TIMEOUT = 180
REBOOT_WANTED = 3010            # pnputil

_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0)


class Child:
    def __init__(self, process: subprocess.Popen):
        self._process = process

    def exit_code(self) -> int | None:
        return self._process.poll()

    def kill(self) -> None:
        self._process.kill()

    def wait(self, seconds: float) -> bool:
        try:
            self._process.wait(seconds)
        except subprocess.TimeoutExpired:
            return False
        return True


class Windows:
    """`folder` holds our programs, `data` what has to survive a restart; only
    administrators may write to either."""

    def __init__(self, folder: Path, data: Path, echo: bool = False):
        self.folder, self.data, self.echo = folder, data, echo
        self._log_lock = threading.Lock()
        self._job = _kill_with_us()

    # -- basics -------------------------------------------------------------

    def log(self, text: str) -> None:
        line = f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S} {text}"
        with self._log_lock, contextlib.suppress(OSError):
            path = self.data / "service.log"
            if path.exists() and path.stat().st_size > MAX_LOG:
                path.replace(path.with_suffix(".old.log"))
            with path.open("a", encoding="utf-8") as f:
                f.write(line + "\n")
        if self.echo and sys.stdout is not None:
            print(line, flush=True)

    now = staticmethod(time.monotonic)
    sleep = staticmethod(time.sleep)

    def _run(self, program: str, *args: str, timeout: float = 120) -> tuple[int, str]:
        """A program of Windows, by its full path: we are SYSTEM."""
        exe = Path(os.environ["SystemRoot"]) / "System32" / program
        try:
            r = subprocess.run([str(exe), *args], capture_output=True, timeout=timeout,
                               stdin=subprocess.DEVNULL, creationflags=_NO_WINDOW)
        except subprocess.TimeoutExpired:
            self.log(f"{program} {args[0]} did not end within {timeout:.0f} s")
            return -1, ""
        return r.returncode, (r.stdout + r.stderr).decode("oem", "replace").strip()

    def missing_files(self) -> list[str]:
        files = [*PROGRAMS, *DRIVER, *(f"firmware/{f}" for pair in FIRMWARE.values() for f in pair)]
        return [f for f in files if not (self.folder / f).is_file()]

    def memory_problem(self) -> str:
        r = subprocess.run([str(self.folder / PROGRAMS[0]), "memory"], capture_output=True,
                           text=True, timeout=60, stdin=subprocess.DEVNULL,
                           creationflags=_NO_WINDOW)
        said = (r.stdout + r.stderr).strip()
        self.log(f"memory: {said}")
        return "" if r.returncode == 0 else said.splitlines()[-1] if said else str(r.returncode)

    # -- the card's driver ----------------------------------------------------

    def card(self) -> Card | None:
        return cards.find_card()

    def our_packages(self) -> list[str]:
        return cards.our_packages(Path(os.environ["SystemRoot"]) / "INF")

    def take_card(self, card: Card) -> None:
        inf = str(self.folder / DRIVER[0])
        code, said = self._run("pnputil.exe", "/add-driver", inf)
        if code not in (0, 259):            # 259: it was there already
            self.log(f"pnputil /add-driver: {said}")
            raise Refused(f"Windows did not accept MultiDrop's radio driver ({code}).")
        newdev = ctypes.WinDLL("newdev", use_last_error=True)
        reboot = wintypes.BOOL()
        hardware = "&".join(card.id.split("&")[:2]) + "&CC_0280"        # as in our INF
        if not newdev.UpdateDriverForPlugAndPlayDevicesW(
                None, wintypes.LPCWSTR(hardware), wintypes.LPCWSTR(inf), 1, ctypes.byref(reboot)):
            raise Refused("Windows did not let MultiDrop use the Wi-Fi card: "
                          f"{ctypes.WinError(ctypes.get_last_error()).strerror}")
        if reboot:
            raise Refused("Windows wants to restart before MultiDrop can use the Wi-Fi card.")
        self.log(f"the card is ours: {self.card()}")

    def remove_package(self, package: str) -> None:
        code, said = self._run("pnputil.exe", "/delete-driver", package, "/uninstall", "/force")
        if code == REBOOT_WANTED:
            self.log("Windows wants a restart to finish removing our driver")
        elif code:
            self.log(f"pnputil /delete-driver {package}: {code} {said}")

    def rescan(self) -> None:
        self._run("pnputil.exe", "/scan-devices")

    @property
    def _backup(self) -> Path:
        return self.data / "wifi-driver"

    def backup_driver(self, card: Card) -> None:
        """A copy of the maker's driver, once per version. Windows keeps its
        own as well, so doing without is no reason to stop."""
        mark = self._backup / "version.txt"
        wanted = f"{card.inf} {card.version}"
        with contextlib.suppress(OSError):
            if mark.read_text() == wanted:
                return
        import shutil
        shutil.rmtree(self._backup, ignore_errors=True)
        self._backup.mkdir(parents=True)
        code, said = self._run("pnputil.exe", "/export-driver", card.inf, str(self._backup))
        if code:
            self.log(f"no copy of the maker's driver: {code} {said}")
        else:
            mark.write_text(wanted)

    def restore_driver(self) -> bool:
        inf = next(iter(sorted(self._backup.rglob("*.inf"))), None)
        if inf is None:
            self.log("there is no copy of the maker's driver")
            return False
        code, said = self._run("pnputil.exe", "/add-driver", str(inf), "/install")
        self.log(f"installed {inf.name}: {code} {said if code else ''}")
        return code in (0, REBOOT_WANTED)

    @contextlib.contextmanager
    def card_lock(self):
        """The service and the watchdog are two processes. A file in our folder,
        because anybody could hold on to a mutex with a name. Windows unlocks
        it when the process dies."""
        import msvcrt
        with (self.data / "lock").open("ab") as f:
            end = self.now() + LOCK_TIMEOUT
            while True:
                f.seek(0)
                try:
                    msvcrt.locking(f.fileno(), msvcrt.LK_NBLCK, 1)
                    break
                except OSError:
                    if self.now() > end:
                        raise TimeoutError("another process is still busy with the "
                                           "Wi-Fi card") from None
                self.sleep(0.5)
            try:
                yield
            finally:
                f.seek(0)
                msvcrt.locking(f.fileno(), msvcrt.LK_UNLCK, 1)

    # -- Windows' own Wi-Fi -----------------------------------------------------

    @property
    def _networks(self) -> Path:
        return self.data / "networks.json"

    @property
    def _owed(self) -> Path:
        return self.data / "networks-owed"

    def owes_wifi(self) -> bool:
        """Is something in networks.json that Windows did not get back yet?"""
        return self._owed.exists()

    def set_owes_wifi(self, owes: bool) -> None:
        if owes:
            _write(self._owed, "")
        else:
            self._owed.unlink(missing_ok=True)

    def save_wifi(self, card: Card) -> None:
        guid = cards.adapter_guid(card)
        if fixed := fixed_addresses(guid):
            raise Refused(f"The Wi-Fi of this PC has a fixed address or DNS server ({fixed}). Windows "
                          "would forget it, so MultiDrop leaves the Wi-Fi card alone. AirDrop works "
                          "with automatic settings (DHCP).")
        saved, was, skipped = [], "", 0
        try:
            with wlan.wlan() as w:
                was = w.connected_to(guid)
                for name, flags in w.networks(guid):
                    if flags & (wlan.GROUP_POLICY | wlan.PER_USER):
                        skipped += 1
                    else:
                        saved.append({"name": name, "xml": w.read(guid, name)})
        except OSError as e:
            raise Refused(f"MultiDrop could not note down your saved Wi-Fi networks ({e}), "
                          "so it leaves the Wi-Fi card alone.") from e
        if was and not any(n["name"] == was for n in saved):
            raise Refused("The Wi-Fi network this PC is on is managed by your organisation or saved "
                          "for one user only. Windows would not reconnect to it afterwards, so "
                          "MultiDrop leaves the Wi-Fi card alone.")
        if any(n["name"] == was and "<useOneX>true" in n["xml"] for n in saved):
            raise Refused("The Wi-Fi network this PC is on asks for a user name (802.1X). Windows would "
                          "forget it, so MultiDrop leaves the Wi-Fi card alone.")
        if self.owes_wifi():            # the last time not all of them came back
            old, names = self._saved(), {n["name"] for n in saved}
            saved += [n for n in old["networks"] if n["name"] not in names]
            was = was or old["connected"]
        _write(self._networks, json.dumps({"connected": was, "networks": saved}))
        self.log(f"{len(saved)} saved networks noted, {skipped} skipped, "
                 f"{'connected' if was else 'not connected'}")

    def _saved(self) -> dict:
        try:
            return json.loads(self._networks.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {"connected": "", "networks": []}

    def restore_wifi(self, card: Card) -> None:
        saved = self._saved()["networks"]
        with wlan.wlan() as w:
            for _ in range(160):
                guid = cards.adapter_guid(card)
                if guid and w.state(guid) is not None:
                    break
                time.sleep(0.25)
            else:
                raise OSError("the Wi-Fi adapter did not appear")
            known = {name for name, _ in w.networks(guid)}
            missing = [n for n in saved if n["name"] not in known]
            failed = 0
            for network in reversed(missing):       # Windows puts each one first
                try:
                    w.add(guid, network["xml"])
                except OSError as e:
                    failed += 1
                    self.log(f"a saved network could not be added again: {e}")
        self.log(f"saved networks: {len(saved)}, added again: {len(missing) - failed}")
        if failed:
            raise OSError(f"{failed} are still missing; MultiDrop tries again the next time")

    def was_connected(self) -> bool:
        return bool(self._saved()["connected"])

    def connected(self, card: Card) -> bool:
        with wlan.wlan() as w:
            return bool(w.connected_to(cards.adapter_guid(card)))

    def reconnect(self, card: Card) -> None:
        with wlan.wlan() as w:
            w.connect(cards.adapter_guid(card), self._saved()["connected"])

    # -- what survives a crash ----------------------------------------------------

    @property
    def _mark(self) -> Path:
        return self.data / "card-taken"

    def is_taken(self) -> bool:
        return self._mark.exists()

    def set_taken(self, taken: bool) -> None:
        if taken:
            _write(self._mark, f"{datetime.datetime.now():%Y-%m-%d %H:%M:%S}\n")
        else:
            self._mark.unlink(missing_ok=True)

    def arm_watchdog(self, seconds: float) -> None:
        when = datetime.datetime.now() + datetime.timedelta(seconds=seconds)
        path = self.data / "watchdog.xml"
        path.write_text(task_xml(when, *service_command("--give-back")), encoding="utf-16")
        code, said = self._run("schtasks.exe", "/Create", "/TN", TASK, "/XML", str(path), "/F")
        if code:
            raise Refused(f"Windows did not accept the task that brings Wi-Fi back ({code}: {said}).")

    def disarm_watchdog(self) -> None:
        if (self.data / "watchdog.xml").exists():
            self._run("schtasks.exe", "/Delete", "/TN", TASK, "/F")
            (self.data / "watchdog.xml").unlink(missing_ok=True)

    # -- our programs ---------------------------------------------------------------

    def stop_leftovers(self) -> None:
        """Ours die with us (_kill_with_us); this is for the case that did not work."""
        for program in PROGRAMS[:2]:
            self._run("taskkill.exe", "/F", "/IM", program)

    def _start(self, program: str, *args: str) -> Child:
        exe = self.folder / program
        with (self.data / f"{exe.stem}.log").open("wb") as out:
            process = subprocess.Popen([str(exe), *args], stdin=subprocess.DEVNULL, stdout=out,
                                       stderr=subprocess.STDOUT, cwd=self.folder,
                                       creationflags=_NO_WINDOW)
        if not _kernel32().AssignProcessToJobObject(self._job, int(process._handle)):
            self.log(f"{program} would outlive the service "
                     f"({ctypes.WinError(ctypes.get_last_error())})")
        return Child(process)

    def start_radio(self, card: Card, channel: int, country: str, seconds: int) -> Child:
        patch, ram = (str(self.folder / "firmware" / f) for f in FIRMWARE[card.chip])
        args = ["serve", "--card", FAMILY.get(card.chip, card.chip), "--channel", str(channel), "--patch", patch,
                "--ram", ram, "--max-seconds", str(seconds), "--data-rate", "54"]
        if country != "00":
            args += ["--country", country]
        return self._start(PROGRAMS[0], *args)

    def start_awdl(self, channel: int) -> Child:
        # -r: nobody needs to know from our log who was near.
        return self._start(PROGRAMS[1], "-c", str(channel), "-S", "intersect", "-r")

    def adapter_up(self) -> bool:
        return adapter_up(ADAPTER)


def service_command(*args: str) -> tuple[str, str]:
    """Program and arguments that run this service's own code."""
    if getattr(sys, "frozen", False):
        return sys.executable, subprocess.list2cmdline(args)
    return sys.executable, subprocess.list2cmdline(["-m", "multidrop_radio", *args])


def task_xml(when: datetime.datetime, program: str, arguments: str) -> str:
    """At `when` as SYSTEM, later if the computer is asleep or off then, and
    again every five minutes until it worked: then we delete the task."""
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>Turns Wi-Fi back on if MultiDrop's AirDrop did not end properly.</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger><Repetition><Interval>PT5M</Interval></Repetition><StartBoundary>{when:%Y-%m-%dT%H:%M:%S}</StartBoundary></TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="system"><UserId>S-1-5-18</UserId></Principal>
  </Principals>
  <Settings>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <StartWhenAvailable>true</StartWhenAvailable>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
  </Settings>
  <Actions Context="system">
    <Exec><Command>{escape(program)}</Command><Arguments>{escape(arguments)}</Arguments></Exec>
  </Actions>
</Task>
"""


def fixed_addresses(guid: str) -> str:
    """What somebody set by hand for this adapter: it belongs to the adapter's
    GUID, and the card gets a new one."""
    import winreg
    for protocol in ("Tcpip", "Tcpip6"):
        try:
            key = winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, rf"SYSTEM\CurrentControlSet\Services"
                                 rf"\{protocol}\Parameters\Interfaces\{guid}")
        except OSError:
            continue
        with key:
            def value(name, key=key):
                try:
                    return winreg.QueryValueEx(key, name)[0]
                except OSError:
                    return None
            if protocol == "Tcpip" and value("EnableDHCP") == 0:
                return ", ".join(a for a in value("IPAddress") or [] if a) or "no DHCP"
            if servers := value("NameServer") or value("ProfileNameServer"):
                return str(servers)
    return ""


class _IfRow(ctypes.Structure):         # MIB_IF_ROW2, as far as we need it
    _fields_ = [("luid", ctypes.c_uint64), ("index", ctypes.c_uint32),
                ("guid", ctypes.c_ubyte * 16), ("alias", ctypes.c_uint16 * 257),
                ("description", ctypes.c_uint16 * 257), ("address_length", ctypes.c_uint32),
                ("addresses", ctypes.c_ubyte * 64), ("mtu", ctypes.c_uint32),
                ("types", ctypes.c_uint32 * 6), ("flags", ctypes.c_ubyte),
                ("status", ctypes.c_uint32), ("rest", ctypes.c_ubyte * 192)]


def adapter_up(name: str) -> bool:
    """Is the network adapter of this name there and up? Its name alone proves
    nothing: Windows still knows it after the adapter is gone."""
    iphlpapi = ctypes.WinDLL("iphlpapi")
    row = _IfRow()
    return not iphlpapi.ConvertInterfaceAliasToLuid(wintypes.LPCWSTR(name), ctypes.byref(row)) \
        and not iphlpapi.GetIfEntry2(ctypes.byref(row)) and row.status == 1


def _write(path: Path, text: str) -> None:
    """On the disk when this returns, and never half."""
    new = path.with_suffix(".new")
    with new.open("w", encoding="utf-8") as f:
        f.write(text)
        f.flush()
        os.fsync(f.fileno())
    new.replace(path)


def _kernel32():
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateJobObjectW.restype = wintypes.HANDLE
    kernel32.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    kernel32.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p,
                                                 wintypes.DWORD]
    return kernel32


def _kill_with_us() -> int:
    """A job object: Windows ends what is in it when our process ends, however."""
    class Limits(ctypes.Structure):     # JOBOBJECT_EXTENDED_LIMIT_INFORMATION
        _fields_ = [("times", ctypes.c_int64 * 2), ("flags", wintypes.DWORD),
                    ("sets", ctypes.c_size_t * 2), ("processes", wintypes.DWORD),
                    ("affinity", ctypes.c_size_t), ("classes", wintypes.DWORD * 2),
                    ("io", ctypes.c_uint64 * 6), ("memory", ctypes.c_size_t * 4)]
    kernel32 = _kernel32()
    job = kernel32.CreateJobObjectW(None, None)
    limits = Limits(flags=0x2000)       # KILL_ON_JOB_CLOSE
    kernel32.SetInformationJobObject(job, 9, ctypes.byref(limits), ctypes.sizeof(limits))
    return job


__all__ = ["ADAPTER", "Child", "FIRMWARE", "Windows", "adapter_up", "service_command",
           "fixed_addresses", "task_xml"]
