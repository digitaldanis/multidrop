"""MultiDrop's own radio on Windows: the service of `multidrop_radio`.

It lends us the Wi-Fi card for some minutes; the PC has no Wi-Fi meanwhile.
The loan belongs to our connection to the service: should MultiDrop crash, the
card goes back. Setting the service up needs admin rights once, so it has a
setup program of its own, which the installer brings along.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
import os
import subprocess
import sys
import threading
from pathlib import Path

from multidrop.core import TransferError
from multidrop_radio import cards, client

from .base import Probe, Radio

log = logging.getLogger(__name__)

SETUP = "MultiDrop-AirDrop-Setup.exe"
RELEASES = "https://github.com/digitaldanis/multidrop/releases/latest"
MARGIN = 60             # MultiDrop ends AirDrop itself; the service only if it does not
OVERTIME = 240          # 60 min + both = the most the service takes (session.SECONDS)
CANCELLED = 1223        # the user said no to Windows' question


class OwnRadio(Radio):
    name = "MultiDrop's AirDrop radio"
    overtime = OVERTIME

    def __init__(self):
        self._connection = None
        self._asking = threading.Lock()         # one question at a time
        self._starting: asyncio.Future | None = None

    def in_charge(self) -> bool:
        return client.installed()

    async def probe(self) -> Probe:
        return await asyncio.to_thread(_probe)

    async def install(self) -> None:
        setup = _setup_program()
        if setup is None:
            raise TransferError(f"{SETUP} is not here; it is on MultiDrop's download page")
        code = await asyncio.to_thread(_run_as_admin, setup)
        if code == CANCELLED:
            raise TransferError("Windows needs your permission to set AirDrop up.")
        if code or not client.installed():
            raise TransferError(f"AirDrop could not be set up ({code}). More is in "
                                "%TEMP%\\multidrop-radio-setup.log.")

    async def start(self, seconds: int) -> None:
        # The thread cannot be interrupted: stop() waits for it.
        self._starting = asyncio.ensure_future(asyncio.to_thread(self._start, seconds))
        await asyncio.shield(self._starting)

    def _start(self, seconds: int) -> None:
        try:
            self._connection = client.reach()
        except OSError as e:
            raise TransferError(f"MultiDrop's AirDrop radio cannot be reached: {e}") from e
        answer = self._ask({"do": "start", "seconds": seconds + OVERTIME + MARGIN,
                            "country": client.country()})
        if not answer.get("ok"):
            raise TransferError(str(answer.get("error") or "the radio did not start"))

    def _ask(self, message: dict) -> dict:
        try:
            with self._asking:
                if self._connection is None:
                    raise OSError("it is off")
                return self._connection.ask(message)
        except (OSError, ValueError) as e:
            raise TransferError(f"MultiDrop's AirDrop radio stopped answering: {e}") from e

    async def stop(self) -> None:
        if self._starting is not None:
            with contextlib.suppress(TransferError):
                await self._starting
            self._starting = None
        connection = self._connection
        if connection is None:
            return
        try:
            answer = await asyncio.to_thread(self._ask, {"do": "stop"})
        finally:
            self._connection = None
            connection.close()
        if answer.get("error"):
            raise TransferError(str(answer["error"]))

    async def alive(self) -> bool:
        try:
            answer = await asyncio.to_thread(self._ask, {"do": "status"})
        except TransferError as e:
            self.ended = str(e)
            return False
        self.ended = str(answer.get("error") or "")
        return answer.get("state") == "on"


def _probe() -> Probe:
    card = cards.find_card()
    if card is None:
        wifi = cards.other_wifi_card()
        return Probe(say=(f"MultiDrop's AirDrop radio cannot drive the {wifi} in this PC yet. "
                          if wifi else "This PC has no built-in Wi-Fi card that can do AirDrop. ")
                     + "It works with MediaTek MT7921, MT7922 and MT7925 (AMD RZ608 and RZ616 "
                       "are among them). iPhones reach this PC with the "
                       "free LocalSend app.", card=wifi)
    probe = Probe(card=card.name, keeps_wifi=False,
                  details={"chip": card.chip, "driver": f"{card.provider} {card.version}".strip()})
    if not client.installed():
        probe.can_install = _setup_program() is not None
        probe.url = "" if probe.can_install else RELEASES
        probe.say = (f"The {card.name} in this PC can do AirDrop, but not with Windows' driver. "
                     "MultiDrop brings a small driver of its own for the minutes AirDrop is on. "
                     "To set it up, Windows asks for permission once. This is new and "
                     "experimental.")
        return probe
    probe.installed = True
    # On our driver: the service is about to give it back, start() sorts that out.
    if not card.started and not card.provider.startswith("MultiDrop"):
        probe.say = f"The {card.name} is switched off. Turn Wi-Fi on in Windows and try again."
    probe.ready = not probe.say
    return probe


def _setup_program() -> Path | None:
    """The installer puts it next to MultiDrop.exe."""
    path = Path(sys.executable).parent / "radio" / SETUP
    return path if path.is_file() else None


def _run_as_admin(program: Path) -> int:
    script = ("try { $p = Start-Process -FilePath $env:MD_PROGRAM -Verb RunAs -Wait -PassThru "
              "-ArgumentList '/SILENT','/SUPPRESSMSGBOXES','/NORESTART' -ErrorAction Stop; "
              f"exit $p.ExitCode }} catch {{ exit {CANCELLED} }}")
    r = subprocess.run(["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", script],
                       env={**os.environ, "MD_PROGRAM": str(program)}, capture_output=True,
                       timeout=900, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return r.returncode


__all__ = ["OwnRadio"]
