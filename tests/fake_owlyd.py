"""A minimal owlyd for tests (private bus): io.github.t4t5.Owly.Radio1."""

# No "from __future__ import annotations": dbus-fast reads the signatures.
import json

from dbus_fast import DBusError, PropertyAccess, Variant
from dbus_fast.aio import MessageBus
from dbus_fast.service import ServiceInterface, dbus_property, method

NAME = "io.github.t4t5.Owly"


class FakeOwlyd(ServiceInterface):
    def __init__(self):
        super().__init__(f"{NAME}.Radio1")
        self.report = {"hardware": True, "missing": [], "mode": "shared", "driver": "mt7925e"}
        self.lease = 0
        self.calls = []
        self.refuse = ""

    @classmethod
    async def start(cls, address):
        self = cls()
        self.bus = await MessageBus(bus_address=address).connect()
        self.bus.export("/io/github/t4t5/Owly", self)
        await self.bus.request_name(NAME)
        return self

    @method()
    def Probe(self) -> "s":  # noqa: N802,F821
        return json.dumps(self.report)

    @method()
    def Acquire(self, duration: "u") -> "ta{sv}":  # noqa: N802,F821
        self.calls.append(("Acquire", duration))
        if self.refuse:
            raise DBusError(f"{NAME}.Error.Busy", self.refuse)
        self.lease = 7
        return [7, {"interface": Variant("s", "awdl0"), "index": Variant("u", 4),
                    "mac": Variant("s", "aa:bb:cc:dd:ee:ff"),
                    "address": Variant("s", "fe80::a8bb:ccff:fedd:eeff"),
                    "announce": Variant("(uuu)", [64, 16400, 1000000])}]

    @method()
    def Release(self, lease: "t"):  # noqa: N802,F821
        self.calls.append(("Release", lease))
        self.lease = 0

    @dbus_property(access=PropertyAccess.READ)
    def Lease(self) -> "t":  # noqa: N802,F821
        return self.lease
