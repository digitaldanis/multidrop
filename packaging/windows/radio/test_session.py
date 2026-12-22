"""One whole session of the service's own code on a real Windows, as SYSTEM, with
a card that does not exist: only its driver, its chip and Windows' Wi-Fi list are
pretended, see Pretended. Run by test_installed.py.

    python test_session.py "C:\\Program Files\\MultiDrop Radio"
"""

from __future__ import annotations

import subprocess
import sys
import tempfile
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "src"))

from multidrop_radio import system as real  # noqa: E402
from multidrop_radio.session import Card, Session  # noqa: E402


class Pretended(real.Windows):
    """Calls what the service calls, but on no card."""

    taken = False

    def card(self):
        if self.taken:
            return Card("PCI\\TEST", "mt7925", provider="MultiDrop", started=True)
        return Card("PCI\\TEST", "mt7925", provider="MediaTek, Inc.", started=True)

    def our_packages(self):
        return ["oem999.inf"] if self.taken else []

    def take_card(self, card):
        self.taken = True

    def remove_package(self, package):
        self.taken = False

    def backup_driver(self, card): ...
    def save_wifi(self, card): ...
    def restore_wifi(self, card): ...

    def start_radio(self, card, channel, country, seconds):
        self._start(real.PROGRAMS[0], "serve", "--card", "loopback", "--channel", str(channel),
                    "--name", r"\\.\pipe\multidrop-other", "--air", "47202:47201")
        self._start(real.PROGRAMS[1], "-n", "-c", str(channel), "-S", "intersect",
                    "-p", r"\\.\pipe\multidrop-other", "-v")
        return self._start(real.PROGRAMS[0], "serve", "--card", "loopback", "--channel",
                           str(channel), "--max-seconds", str(seconds), "--air", "47201:47202")

    def _start(self, program, *args):       # the log of the second pair elsewhere
        if "multidrop-other" in " ".join(args):
            folder, self.data = self.data, self.data / "other"
            self.data.mkdir(exist_ok=True)
            try:
                return super()._start(program, *args)
            finally:
                self.data = folder
        return super()._start(program, *args)


def main(folder: Path) -> int:
    ok = True

    def check(good, what):
        nonlocal ok
        ok = ok and bool(good)
        print("ok  " if good else "FAIL", what, flush=True)

    check(not real.adapter_up(real.ADAPTER), "no awdl0 before")
    data = Path(tempfile.mkdtemp(prefix="multidrop-session-"))
    system = Pretended(folder, data, echo=True)
    session = Session(system)
    begun = time.monotonic()
    try:
        session.start(120, "DE")
        print(f"on after {time.monotonic() - begun:.1f} s", session.status())
        check(system.is_taken(), "the loan is noted down")
        said = subprocess.run(["schtasks.exe", "/Query", "/TN", real.TASK, "/V", "/FO", "LIST"],
                              capture_output=True, text=True).stdout
        check("--give-back" in said and "SYSTEM" in said, "Windows has the watchdog task")
        said = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                               "Get-NetAdapter awdl0 | Format-List Name,Status,InterfaceDescription,"
                               "MacAddress; Get-NetIPAddress -InterfaceAlias awdl0 | "
                               "Format-Table IPAddress,PrefixLength,AddressState; "
                               "Get-NetIPInterface -InterfaceAlias awdl0 | Format-Table "
                               "AddressFamily,NlMtu,InterfaceMetric,ConnectionState"],
                              capture_output=True, text=True)
        print(said.stdout, said.stderr)
        check("fe80::" in said.stdout, "awdl0 has its link-local address")
        time.sleep(12)
        check(session.state == "on", "still on after a while")
    except Exception as e:
        check(False, f"{type(e).__name__}: {e}")
    begun = time.monotonic()
    session.stop()
    print(f"off after {time.monotonic() - begun:.1f} s", session.status())
    check(session.state == "off" and not session.error, "ended without a mistake")
    check(not system.is_taken() and not system.taken, "the card is back")
    check(not (data / "watchdog.xml").exists(), "the watchdog task is gone")
    begun = time.monotonic()
    while real.adapter_up(real.ADAPTER) and time.monotonic() - begun < 15:
        time.sleep(0.2)
    check(not real.adapter_up(real.ADAPTER), f"awdl0 is gone {time.monotonic() - begun:.1f} s later")
    for log in sorted(data.rglob("*.log")):
        if log.name != "service.log":
            print(f"---- {log.relative_to(data)}\n{log.read_text('utf-8', 'replace')[-2500:]}")
    other = (data / "other" / "multidrop-awdl.log").read_text("utf-8", "replace")
    check("peer" in other, "the other radio has seen this computer over the air")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.stdout.reconfigure(encoding="utf-8")
    sys.exit(main(Path(sys.argv[1])))
