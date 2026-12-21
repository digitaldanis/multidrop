"""AWDL radios: what gives this computer an `awdl0` interface.

AirDrop runs over AWDL, Apple's own Wi-Fi link. That needs more rights than
MultiDrop has, so a system service does it:

* Windows: our own, `multidrop_radio` with native/ (own.py),
* Linux: owlyd, which our package multidrop-radio brings (owly.py), or
  omdrop-owl's helper if that is installed (omdrop.py),
* or any other program that brings up `awdl0` by itself; nothing to control
  there, AirDrop just follows the interface (daemon/airdrop.py).

Every radio is a `Radio`; daemon/airdrop.py is the only user.
"""

from __future__ import annotations

import sys

from .base import Probe, Radio


def radios() -> list[Radio]:
    """The radios this system could have, best first."""
    if sys.platform == "win32":
        from .own import OwnRadio
        return [OwnRadio()]
    if sys.platform == "linux":
        from .omdrop import OmdropRadio
        from .owly import OwlyRadio
        return [OwlyRadio(), OmdropRadio()]
    return []


async def choose(candidates: list[Radio]) -> tuple[Radio | None, Probe]:
    """The first radio that is ready. If none is: the first installed one, with
    what stands in its way, or none and how to get one."""
    blocked: tuple[Radio, Probe] | None = None
    hint = Probe(say="MultiDrop has no AirDrop radio for this system.")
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
