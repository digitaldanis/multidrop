"""The AirDrop wake-up advertisement on Linux: BlueZ over D-Bus (see ble.py)."""

# No "from __future__ import annotations": dbus-fast reads the D-Bus
# signatures from the annotations at runtime.
from dbus_fast import PropertyAccess, Variant
from dbus_fast.service import dbus_property

from multidrop.backends.quickshare.ble import Advertisement, BleAdvertiser

OBJECT_PATH = "/org/multidrop/airdrop/advertisement0"


class _AirDropAdvertisement(Advertisement):
    def __init__(self, company: int, value: bytes, connectable: bool):
        super().__init__(connectable)
        self._company = company
        self._value = value

    @dbus_property(access=PropertyAccess.READ)
    def ManufacturerData(self) -> "a{qv}":  # noqa: N802,F821
        return {self._company: Variant("ay", self._value)}


def advertisement(company: int, value: bytes, connectable: bool = False) -> BleAdvertiser:
    return BleAdvertiser(_AirDropAdvertisement(company, value, connectable), OBJECT_PATH)
