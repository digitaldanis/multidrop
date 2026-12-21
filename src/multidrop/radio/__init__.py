"""AWDL radios: the programs that give this computer an `awdl0` interface.

AirDrop runs over AWDL, Apple's own Wi-Fi link. MultiDrop speaks AirDrop
itself (backends/airdrop) but drives no Wi-Fi card: that is the job of a
separate program, one of

* Linux: Owly's system service (owly.py), or omdrop-owl's helper (omdrop.py),
* Windows: nekodrop's service (nekodrop.py),
* any other program that brings up `awdl0` by itself; nothing to control
  there, AirDrop just follows the interface (daemon/airdrop.py).

Every radio is a `Radio`; daemon/airdrop.py is the only user.
"""

from __future__ import annotations

import sys

from .base import Probe, Radio


def radios() -> list[Radio]:
    """The radios this system could have, best first."""
    if sys.platform == "win32":
        from .nekodrop import NekodropRadio
        return [NekodropRadio()]
    if sys.platform == "linux":
        from .omdrop import OmdropRadio
        from .owly import OwlyRadio
        return [OwlyRadio(), OmdropRadio()]
    return []


async def choose(candidates: list[Radio]) -> tuple[Radio | None, Probe]:
    """The first radio that is ready. If none is: the first installed one, with
    what stands in its way, or none and how to get one."""
    blocked: tuple[Radio, Probe] | None = None
    hint = Probe(say="AirDrop needs a Wi-Fi radio program; there is none for this system.")
    for i, radio in enumerate(candidates):
        probe = await radio.probe()
        if probe.ready:
            return radio, probe
        if probe.installed and blocked is None:
            blocked = radio, probe
        elif i == 0:
            hint = probe
    return blocked or (None, hint)


__all__ = ["Probe", "Radio", "choose", "radios"]
