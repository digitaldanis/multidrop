"""Installs dist/MultiDrop-AirDrop-Setup.exe on this computer, tries everything
that works without one of the Wi-Fi cards, and uninstalls it. For CI: it needs
administrator rights and a computer nobody minds about.

    python packaging/windows/radio/test_installed.py

What it cannot show is a real card: whether the chip starts and its radio is on
the air. Everything around that is real here: the signed driver is loaded by
Windows, the service runs as SYSTEM, the AWDL daemon has its network adapter.
"""

from __future__ import annotations

import ctypes
import os
import subprocess
import sys
import time
import uuid
from ctypes import wintypes
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "src"))
os.environ.pop("PSModulePath", None)        # PowerShell 7's keeps Windows' own from working

from multidrop_radio import cards, pipe  # noqa: E402

APP = Path(os.environ["ProgramFiles"]) / "MultiDrop Radio"
DATA = APP / "data"
SETUP = ROOT / "dist" / "MultiDrop-AirDrop-Setup.exe"
SETUP_LOG = Path(os.environ["TEMP"]) / "multidrop-radio-setup.log"
SILENT = ("/VERYSILENT", "/SUPPRESSMSGBOXES", "/NORESTART")
HARDWARE = r"PCI\VEN_14C3&DEV_0616&CC_0280"          # an AMD RZ616
INF = Path(os.environ["SystemRoot"]) / "INF"


def check(ok, what: str) -> None:
    if not ok:
        raise SystemExit(f"FAIL: {what}")
    print("ok ", what, flush=True)


def run(*command: str, timeout: float = 300) -> tuple[int, str]:
    r = subprocess.run(command, capture_output=True, timeout=timeout, stdin=subprocess.DEVNULL)
    return r.returncode, (r.stdout + r.stderr).decode("oem", "replace").strip()


def powershell(script: str) -> str:
    code, said = run("powershell.exe", "-NoProfile", "-Command", script)
    return said if not code else f"error {code}: {said}"


def service_state() -> str:
    said = run("sc.exe", "query", "MultiDropRadio")[1]
    return next((line.split()[3] for line in said.splitlines() if "STATE" in line), "none")


def wait_for(state: str, seconds: float) -> bool:
    end = time.monotonic() + seconds
    while service_state() != state:
        if time.monotonic() > end:
            return False
        time.sleep(0.5)
    return True


def as_system(*command: str, seconds: float = 240) -> str:
    """Runs a command as SYSTEM through the task scheduler; what it said."""
    out = Path(os.environ["SystemRoot"]) / "Temp" / f"multidrop-{uuid.uuid4().hex}.txt"
    script = out.with_suffix(".cmd")
    script.write_text(f"@{subprocess.list2cmdline(command)} > \"{out}\" 2>&1\n"
                      f"@>> \"{out}\" echo exit code %ERRORLEVEL%\n")
    task = "MultiDrop test"
    try:
        check(run("schtasks.exe", "/Create", "/TN", task, "/TR", str(script), "/SC", "ONCE",
                  "/ST", "00:00", "/RU", "SYSTEM", "/F")[0] == 0, f"task for {Path(command[0]).name}")
        run("schtasks.exe", "/Run", "/TN", task)
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            time.sleep(0.5)
            text = out.read_text("utf-8", "replace") if out.exists() else ""
            if "exit code " in text:
                return text
        return text + "\n(did not end)"
    finally:
        run("schtasks.exe", "/End", "/TN", task)
        run("schtasks.exe", "/Delete", "/TN", task, "/F")
        script.unlink(missing_ok=True)


# -- the driver --------------------------------------------------------------------

class _DevInfo(ctypes.Structure):
    _fields_ = [("size", wintypes.DWORD), ("guid", ctypes.c_ubyte * 16),
                ("instance", wintypes.DWORD), ("reserved", ctypes.c_void_p)]


def pretend_card():
    """A device without hardware that has the card's name; its DEVINST."""
    setupapi = ctypes.WinDLL("setupapi", use_last_error=True)
    setupapi.SetupDiCreateDeviceInfoList.restype = ctypes.c_void_p
    guid = (ctypes.c_ubyte * 16).from_buffer_copy(
        uuid.UUID("c04f48d0-000b-4491-aee3-c85d41d1804c").bytes_le)
    devices = ctypes.c_void_p(setupapi.SetupDiCreateDeviceInfoList(guid, None))
    info = _DevInfo(size=ctypes.sizeof(_DevInfo))
    ids = ctypes.create_unicode_buffer(HARDWARE + "\0")
    for what, ok in (
        ("create", lambda: setupapi.SetupDiCreateDeviceInfoW(
            devices, wintypes.LPCWSTR("MULTIDROPTEST"), guid, None, None, 1, ctypes.byref(info))),
        ("name", lambda: setupapi.SetupDiSetDeviceRegistryPropertyW(
            devices, ctypes.byref(info), 1, ids, ctypes.sizeof(ids))),
        ("register", lambda: setupapi.SetupDiCallClassInstaller(
            0x19, devices, ctypes.byref(info))),
    ):
        if not ok():
            raise SystemExit(f"FAIL: pretended card, {what}: {ctypes.WinError(ctypes.get_last_error())}")
    return info.instance


def driver_status(device: int) -> tuple[str, int, int]:
    """INF on the device, its problem code and the NTSTATUS behind it."""
    cfgmgr = ctypes.WinDLL("cfgmgr32")
    status, problem = ctypes.c_uint32(), ctypes.c_uint32()
    cfgmgr.CM_Get_DevNode_Status(ctypes.byref(status), ctypes.byref(problem), device, 0)
    key = cards._Key.from_buffer_copy(          # DEVPKEY_Device_ProblemStatus
        uuid.UUID("4340a6c5-93fa-4706-972c-7b648008a5a7").bytes_le + (12).to_bytes(4, "little"))
    kind, size, value = ctypes.c_uint32(), ctypes.c_uint32(4), ctypes.c_uint32()
    cfgmgr.CM_Get_DevNode_PropertyW(device, ctypes.byref(key), ctypes.byref(kind),
                                    ctypes.byref(value), ctypes.byref(size), 0)
    return (cards._property(cfgmgr, device, cards._DRIVER_PROPERTY, cards._INF), problem.value,
            value.value)


def test_driver() -> None:
    inf = APP / "driver" / "multidrop_card.inf"
    code, said = run("pnputil.exe", "/add-driver", str(inf))
    print(said)
    check(code == 0, "Windows takes the driver we signed on this computer")
    ours = cards.our_packages(INF)
    check(len(ours) == 1, f"we find it again: {ours}")

    device = pretend_card()
    newdev = ctypes.WinDLL("newdev", use_last_error=True)
    reboot = wintypes.BOOL()
    done = newdev.UpdateDriverForPlugAndPlayDevicesW(
        None, wintypes.LPCWSTR(HARDWARE), wintypes.LPCWSTR(str(inf)), 1, ctypes.byref(reboot))
    print("UpdateDriverForPlugAndPlayDevices:", bool(done),
          ctypes.WinError(ctypes.get_last_error()) if not done else "", "restart:", bool(reboot))
    name, problem, status = driver_status(device)
    print(f"driver {name}, problem {problem}, status {status:#x}")
    check(name == ours[0], "Windows puts the driver on the card")
    # Our own answer to a card without a register window, so our code did run.
    check(problem == 10 and status == 0xC0000182,
          "Windows loads and runs it (it refuses a card without registers)")
    code, said = run("pnputil.exe", "/delete-driver", ours[0], "/uninstall", "/force")
    check(code in (0, 3010), f"it goes away again ({code})")
    check(not cards.our_packages(INF), "nothing of it is left in Windows")
    print(run("pnputil.exe", "/remove-device", r"ROOT\MULTIDROPTEST\0000")[1])


# -- the service ---------------------------------------------------------------------

def test_service() -> None:
    check(run("sc.exe", "start", "MultiDropRadio")[0] in (0, 1056), "the service starts")
    check(wait_for("RUNNING", 30), "it runs")
    c = pipe.connect()              # also checks that the pipe belongs to SYSTEM
    said = c.ask({"do": "status"})
    print(said)
    check(said["ok"] and said["state"] == "off", "it answers over its pipe")
    said = c.ask({"do": "start", "seconds": 60, "country": "DE"})
    print(said)
    check(not said["ok"] and "card" in said["error"].lower(), "no card: it says so")
    c.close()
    check(not (DATA / "card-taken").exists(), "and has touched nothing")
    check(wait_for("STOPPED", 90), "it ends by itself when nobody needs it")


# -- AirDrop -------------------------------------------------------------------------

def test_transfer() -> None:
    """This Windows and another computer (a Linux in WSL 2) send each other files,
    with Windows' firewall on and only the rules that MultiDrop asks for."""
    from multidrop import winshell
    from multidrop.config import Config
    netsh = ("netsh", "advfirewall")
    run(*netsh, "set", "allprofiles", "state", "on")
    winshell.allow_network([Config().airdrop.port], [5353])
    try:
        r = subprocess.run([sys.executable, str(ROOT / "native/awdl/tests/test_transfer.py"),
                            str(APP / "multidrop-radio.exe"), str(APP / "multidrop-awdl.exe"),
                            str(ROOT / "build/other-computer")],
                           env={**os.environ, "PYTHONUTF8": "1"}, timeout=600)
        check(r.returncode == 0, "AirDrop to and from another computer over awdl0, through the firewall")
    finally:
        for rule in (winshell.FIREWALL_RULE, winshell.LINK_LOCAL_RULE):
            run(*netsh, "firewall", "delete", "rule", f"name={rule}")


def main() -> None:
    p = subprocess.run([str(SETUP), *SILENT])
    print(SETUP_LOG.read_text("utf-8", "replace") if SETUP_LOG.exists() else "no setup log")
    check(p.returncode == 0, "setup exit code 0")
    check((APP / "MultiDropRadio.exe").is_file(), "installed")

    acl = powershell(f"(Get-Acl '{DATA}').Sddl")
    print(acl)
    check(";;;SY)" in acl and ";;;BA)" in acl and acl.count("(") == 2,
          "only administrators may read the service's folder")
    certificates = "(Get-ChildItem Cert:\\{} | Where-Object Subject -like '*MultiDrop*').Count"
    check(powershell(certificates.format("LocalMachine\\Root")) == "1", "certificate in place")
    path = powershell(r"(Get-ItemProperty HKLM:\SYSTEM\CurrentControlSet\Services\MultiDropRadio).ImagePath")
    check(path.startswith('"') and path.endswith('"'), f"the service's path is quoted: {path}")
    check(powershell(certificates.format("LocalMachine\\My")) in ("", "0"), "its private key is gone")

    test_service()
    said = as_system(str(APP / "MultiDropRadio.exe"), "--check")
    print(said)
    check("missing files: none" in said and "memory: ok" in said, "as SYSTEM it gets the memory it needs")
    test_driver()
    for time_ in ("", ", and again"):
        said = as_system(sys.executable, str(Path(__file__).with_name("test_session.py")), str(APP))
        print(said)
        check("exit code 0" in said, f"a whole session with a pretended card{time_}")

    test_transfer()

    # An update over the running service, and away with it.
    run("sc.exe", "start", "MultiDropRadio")
    check(subprocess.run([str(SETUP), *SILENT]).returncode == 0, "installed again over itself")
    check(powershell(certificates.format("LocalMachine\\Root")) == "1", "still one certificate")
    subprocess.run([str(next(APP.glob("unins*.exe"))), *SILENT])
    for _ in range(120):
        if not (APP / "MultiDropRadio.exe").exists():
            break
        time.sleep(1)
    print(SETUP_LOG.read_text("utf-8", "replace")[-1500:])
    check(not (APP / "MultiDropRadio.exe").exists(), "uninstalled: programs gone")
    check(service_state() == "none", "uninstalled: service gone")
    check(not DATA.exists(), "uninstalled: data gone")
    for store in ("Root", "TrustedPublisher"):
        check(powershell(certificates.format(f"LocalMachine\\{store}")) in ("", "0"),
              f"uninstalled: certificate gone from {store}")
    check(not cards.our_packages(INF), "uninstalled: driver gone")
    print("PASS")


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    main()
