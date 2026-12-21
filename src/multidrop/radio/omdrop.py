"""omdrop-owl's packaged radio helper, run through pkexec (Linux).

The helper owns the hardware profiles, OWL, the AirDrop announcements, its
time limit and Wi-Fi restoration; its polkit action lets the user of the
local seat run it without a password.
"""

from __future__ import annotations

import asyncio
import json
import os
import shutil
from pathlib import Path

from multidrop.config import AirDropConfig
from multidrop.core import TransferError

from .base import Probe, Radio

HELPER = Path("/usr/lib/omdrop/omdrop-discoverable")
OTHER_STARTED = 5       # exit code: another process won the start race


def _env() -> dict[str, str]:
    """The helper calls `iw`, which many distributions keep in /usr/sbin; without
    it on PATH it reports that there is no Wi-Fi card."""
    path = os.environ.get("PATH", "/usr/local/bin:/usr/bin:/bin")
    return {**os.environ, "PATH": f"{path}:/usr/sbin:/sbin"}


class OmdropRadio(Radio):
    name = "omdrop-owl"

    def __init__(self):
        self.owned = False

    async def _call(self, *args: str, privileged: bool = False,
                    timeout: float = 5) -> tuple[int, str]:
        argv = [str(HELPER), *args]
        if privileged:
            if not shutil.which("pkexec"):
                raise TransferError("pkexec is missing; install polkit")
            argv.insert(0, "pkexec")
        try:
            proc = await asyncio.create_subprocess_exec(
                *argv, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.PIPE, env=_env())
        except OSError as e:
            raise TransferError(f"cannot run omdrop-owl: {e}") from e
        try:
            stdout, stderr = await asyncio.wait_for(proc.communicate(), timeout)
        except (TimeoutError, asyncio.CancelledError) as e:
            if proc.returncode is None:
                proc.kill()
            await proc.communicate()
            if isinstance(e, asyncio.CancelledError):
                raise
            raise TransferError(f"omdrop-owl {args[0]} did not answer in time") from e
        if proc.returncode not in (0, OTHER_STARTED) \
                or (proc.returncode == OTHER_STARTED and args[0] != "start"):
            detail = stderr.decode(errors="replace").strip() \
                or stdout.decode(errors="replace").strip()
            raise TransferError(f"omdrop-owl {args[0]} failed ({proc.returncode}): {detail}")
        return proc.returncode, stdout.decode(errors="replace")

    async def _json(self, command: str) -> dict:
        _, raw = await self._call(command, "--json")
        try:
            data = json.loads(raw)
            if not isinstance(data, dict):
                raise ValueError("expected object")
        except ValueError as e:
            raise TransferError(f"invalid omdrop-owl {command} response") from e
        return data

    async def _visible(self) -> bool:
        return (await self._json("status")).get("visible") is True

    async def probe(self) -> Probe:
        if not HELPER.is_file():
            return Probe(say="omdrop-owl is not installed")
        try:
            data = await self._json("probe")
        except TransferError as e:
            return Probe(installed=True, say=str(e))
        return from_report(data)

    async def start(self, seconds: int) -> None:
        if await self._visible():
            raise TransferError("AirDrop is already on in another program; turn it off there first")
        # On failure the helper rolls back partial setup itself.
        code, _ = await self._call("start", str(seconds), privileged=True, timeout=120)
        if code == OTHER_STARTED:
            raise TransferError("AirDrop was turned on by another program at the same time")
        self.owned = True

    async def stop(self) -> None:
        if self.owned:
            self.owned = False
            await self._call("stop", privileged=True, timeout=90)

    async def alive(self) -> bool:
        return await self._visible()

    def announce(self, cfg: AirDropConfig) -> None:
        # The helper announces with raw frames, under the interface's MAC.
        cfg.service_id = "mac"
        cfg.mdns = False


def from_report(data: dict) -> Probe:
    """A Probe from the report omdrop-owl and Owly share: {"hardware",
    "missing": [{"id", "say"}], and with Owly also "mode", "driver" …}."""
    missing = [m for m in data.get("missing") or [] if isinstance(m, dict)]
    mode = data.get("mode")
    return Probe(
        installed=True,
        ready=data.get("hardware") is True and not missing,
        say=" ".join(str(m.get("say", "")) for m in missing)
            or ("" if data.get("hardware") is True else "This Wi-Fi card cannot do AirDrop."),
        card=str(data.get("driver") or ""),
        keeps_wifi=None if not mode else mode in ("shared", "concurrent"),
        wrong_channel=bool(missing) and all(m.get("id") == "radio" for m in missing),
        details=data)


__all__ = ["HELPER", "OmdropRadio", "from_report"]
