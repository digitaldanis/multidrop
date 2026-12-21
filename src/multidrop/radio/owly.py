"""The radio service on Linux, over the system D-Bus.

It is owlyd (https://github.com/t4t5/owly), which our package multidrop-radio
brings; Owly's own package works as well. API `io.github.t4t5.Owly.Radio1`: Acquire()
lends the radio for some seconds and brings `awdl0` up, Release() gives it
back and returns once Wi-Fi is restored. The lease ends by itself when its
time is up or when we drop off the bus, so a crash never leaves the Wi-Fi
card behind. polkit lets the user of the local seat do this without a
password. owlyd does not announce anything; MultiDrop does, in the rhythm the
link asks for.
"""

from __future__ import annotations

import asyncio
import json
import logging

from multidrop.config import AirDropConfig
from multidrop.core import TransferError

from .base import Probe, Radio
from .omdrop import from_report

log = logging.getLogger(__name__)

NAME = "io.github.t4t5.Owly"
PATH = "/io/github/t4t5/Owly"
RADIO = "io.github.t4t5.Owly.Radio1"
PROPERTIES = "org.freedesktop.DBus.Properties"
MISSING = {"org.freedesktop.DBus.Error.ServiceUnknown",
           "org.freedesktop.DBus.Error.NameHasNoOwner",
           "org.freedesktop.DBus.Error.Spawn.ServiceNotFound"}
URL = "https://github.com/digitaldanis/multidrop/blob/main/docs/AIRDROP.md#linux"


class OwlyError(TransferError):
    def __init__(self, error: str, message: str):
        super().__init__(message or error)
        self.error = error


class OwlyRadio(Radio):
    name = "the AirDrop radio"

    def __init__(self, bus_address: str | None = None):
        self._address = bus_address     # tests: a private bus
        self._bus = None                # kept while we hold a lease
        self._lease = 0
        self._announce: tuple[int, int, int] | None = None

    async def _connect(self):
        from dbus_fast import BusType
        from dbus_fast.aio import MessageBus
        try:
            return await MessageBus(bus_address=self._address, bus_type=BusType.SYSTEM).connect()
        except Exception as e:
            raise TransferError(f"no system D-Bus: {e}") from e

    @staticmethod
    async def _call(bus, member: str, signature: str = "", body: list | None = None,
                    interface: str = RADIO, timeout: float = 10) -> list:
        from dbus_fast import Message, MessageType
        try:
            reply = await asyncio.wait_for(bus.call(Message(
                destination=NAME, path=PATH, interface=interface, member=member,
                signature=signature, body=body or [])), timeout)
        except TimeoutError:
            raise TransferError(f"the AirDrop radio did not answer in time ({member})") from None
        if reply.message_type is MessageType.ERROR:
            raise OwlyError(reply.error_name or "", str(reply.body[0]) if reply.body else "")
        return reply.body

    async def probe(self) -> Probe:
        try:
            bus = await self._connect()
        except TransferError as e:
            return Probe(say=str(e), url=URL)
        try:
            [report] = await self._call(bus, "Probe")
            data = json.loads(report)
            if not isinstance(data, dict):
                raise ValueError("expected an object")
            return from_report(data)
        except OwlyError as e:
            if e.error in MISSING:
                return Probe(say="AirDrop needs MultiDrop's radio service for your Wi-Fi card. "
                                 "Install the package multidrop-radio, then try again.", url=URL)
            return Probe(installed=True, say=f"AirDrop radio: {e}")
        except (TransferError, ValueError) as e:
            return Probe(installed=True, say=f"AirDrop radio: {e}")
        finally:
            bus.disconnect()

    async def start(self, seconds: int) -> None:
        bus = await self._connect()
        try:
            # Exclusive mode takes the station down first, which can take a while.
            lease, link = await self._call(bus, "Acquire", "u", [seconds], timeout=60)
        except BaseException as e:
            bus.disconnect()            # ends a lease that was granted meanwhile
            if isinstance(e, OwlyError):
                raise TransferError(f"AirDrop radio: {e}") from None
            raise
        self._bus, self._lease = bus, lease
        burst = link.get("announce")
        self._announce = tuple(burst.value) if burst is not None else None

    async def stop(self) -> None:
        bus, lease = self._bus, self._lease
        self._bus, self._lease = None, 0
        if bus is None:
            return
        try:
            await self._call(bus, "Release", "t", [lease], timeout=45)
        except TransferError as e:
            log.debug("release: %s", e)     # already over: its time was up, the link was lost
        finally:
            bus.disconnect()

    async def alive(self) -> bool:
        if self._bus is None or not self._bus.connected:
            return False
        try:
            [value] = await self._call(self._bus, "Get", "ss", [RADIO, "Lease"], PROPERTIES)
        except TransferError as e:
            log.debug("lease: %s", e)
            return False
        return value.value == self._lease

    def announce(self, cfg: AirDropConfig) -> None:
        cfg.mdns, cfg.service_id = True, "mac"
        if self._announce:
            copies, gap, pause = self._announce         # µs between copies, between bursts
            cfg.announce_burst = copies
            cfg.announce_gap = gap / 1e6
            cfg.announce_interval = pause / 1e6


__all__ = ["OwlyRadio"]
