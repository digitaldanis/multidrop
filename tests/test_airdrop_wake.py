"""The Bluetooth wake-up, against a fake BlueZ on a private D-Bus."""

import asyncio
import sys

import pytest

if sys.platform != "linux":
    pytest.skip("BlueZ is Linux only", allow_module_level=True)

from dbus_fast import DBusError, Message, Variant  # noqa: E402
from dbus_fast.aio import MessageBus  # noqa: E402
from dbus_fast.service import ServiceInterface, method  # noqa: E402

from multidrop.backends.airdrop import AirDropBackend, ble  # noqa: E402


class Objects(ServiceInterface):
    def __init__(self):
        super().__init__("org.freedesktop.DBus.ObjectManager")

    @method()
    def GetManagedObjects(self) -> "a{oa{sa{sv}}}":  # noqa: N802,F722
        return {"/org/bluez/hci0": {"org.bluez.Adapter1": {"Powered": Variant("b", True)},
                                    "org.bluez.LEAdvertisingManager1": {}}}


class Manager(ServiceInterface):
    """Reads an advertisement's properties the way bluetoothd does."""

    def __init__(self, bus):
        super().__init__("org.bluez.LEAdvertisingManager1")
        self.bus, self.refuse, self.seen, self.active = bus, set(), [], []
        self.sender = ""

    @method()
    async def RegisterAdvertisement(self, path: "o", options: "a{sv}"):  # noqa: N802,F821,F722
        answer = await self.bus.call(Message(
            destination=self.sender, path=path, interface="org.freedesktop.DBus.Properties",
            member="GetAll", signature="s", body=["org.bluez.LEAdvertisement1"]))
        properties = answer.body[0]
        self.seen.append(properties)
        if properties["Type"].value in self.refuse:
            raise DBusError("org.bluez.Error.NotPermitted", "Maximum advertisements reached")
        self.active.append(path)

    @method()
    def UnregisterAdvertisement(self, path: "o"):  # noqa: N802,F821
        if path not in self.active:
            raise DBusError("org.bluez.Error.DoesNotExist", "Does Not Exist")
        self.active.remove(path)


@pytest.fixture
async def bluez(private_bus, monkeypatch):
    monkeypatch.setenv("DBUS_SYSTEM_BUS_ADDRESS", private_bus)
    bus = await MessageBus(bus_address=private_bus).connect()
    manager = Manager(bus)

    def remember(message):
        if message.member == "RegisterAdvertisement":
            manager.sender = message.sender
    bus.add_message_handler(remember)
    bus.export("/", Objects())
    bus.export("/org/bluez/hci0", manager)
    await bus.request_name("org.bluez")
    yield manager
    bus.disconnect()


@pytest.fixture
def pc(make_config):
    cfg = make_config("pc")
    cfg.airdrop.ble = True
    return AirDropBackend(cfg)


async def test_sent_often_and_connectable(bluez, pc):
    async with pc._wake():
        assert len(bluez.active) == 1
    await pc._end_ble()
    assert not bluez.active
    [seen] = bluez.seen
    assert seen["Type"] == Variant("s", "peripheral")
    assert seen["MinInterval"] == seen["MaxInterval"] == Variant("u", 100)
    value = seen["ManufacturerData"].value[0x004C].value
    assert len(value) == 20 and value[:3] == b"\x05\x12\x40" and value[6:] == \
        bytes(4) + b"\x03" + bytes(9)


async def test_plain_kind_if_connectable_is_refused(bluez, pc):
    bluez.refuse = {"peripheral"}
    adv = await pc._advertise()
    assert adv and len(bluez.active) == 1
    await adv.stop()
    assert not bluez.active
    assert [s["Type"].value for s in bluez.seen] == ["peripheral", "broadcast"]


async def test_no_bluetooth_is_only_a_warning(bluez, pc, caplog):
    bluez.refuse = {"peripheral", "broadcast"}
    assert await pc._advertise() is None
    assert "AirDrop wake-up: BLE advertising unavailable" in caplog.text


async def test_a_start_that_is_cancelled_leaves_nothing(bluez, pc):
    task = asyncio.ensure_future(pc._advertise())
    while not bluez.seen:               # BlueZ is reading it, its answer is not here yet
        await asyncio.sleep(0)
    task.cancel()
    await asyncio.gather(task, return_exceptions=True)
    await asyncio.sleep(0.1)
    assert task.cancelled() and not bluez.active


async def test_connectable_can_be_turned_off(bluez, pc):
    pc.ad.ble_connectable = False
    await (await pc._advertise()).stop()
    assert [s["Type"].value for s in bluez.seen] == ["broadcast"]


async def test_a_search_and_a_send_at_once_share_one(pc, monkeypatch):
    """The second start used to overwrite the first one, which then ran forever."""
    started, running = [], []

    class Slow:
        async def start(self):
            started.append(self)
            await asyncio.sleep(0.02 * len(started))
            if len(started) > 1:
                raise ble.BleError("only one at a time")
            running.append(self)

        async def stop(self):
            running.remove(self)

    monkeypatch.setattr(ble, "advertiser", lambda *a: Slow())
    pc.ad.ble_linger = 0

    async def use():
        async with pc._wake():
            await asyncio.sleep(0.1)
            assert len(running) == 1
    await asyncio.gather(use(), use())
    assert len(started) == 1 and not running


@pytest.mark.parametrize("linger", [0, 30])
@pytest.mark.parametrize("after", [0.02, 0.1])      # while it starts, while it runs
async def test_nothing_is_left_when_airdrop_is_switched_off(pc, monkeypatch, linger, after):
    running = []

    class Slow:
        async def start(self):
            await asyncio.sleep(0.05)
            running.append(self)

        async def stop(self):
            running.remove(self)

    monkeypatch.setattr(ble, "advertiser", lambda *a: Slow())
    pc.ad.ble_linger = linger

    async def use():
        async with pc._wake():
            await asyncio.sleep(0.1)
    search = asyncio.ensure_future(use())
    await asyncio.sleep(after)
    assert len(running) == (after > 0.05)
    await pc.stop()
    await search
    assert not running and pc._ble_users == 0 and pc._ble_stop is None


def test_every_search_has_its_own_tag():
    tags = {bytes(ble.advertiser()._advertisement._value[3:6]) for _ in range(8)}
    assert len(tags) > 1
