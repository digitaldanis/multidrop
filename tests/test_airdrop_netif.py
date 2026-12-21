"""Finding awdl0 as Linux and Windows show it, and Windows' Bluetooth LE."""

import sys
from types import SimpleNamespace

import pytest

from multidrop.backends.airdrop import netif

def adapter(name, friendly, index, *addresses, description="Wintun Userspace Tunnel"):
    """Shaped like ifaddr 0.2.0 on Windows (_win32.py): `name` is the GUID,
    `nice_name` the adapter's description, and the friendly name ("awdl0")
    is only on each address, as IP.nice_name."""
    ips = [SimpleNamespace(ip=(a, 0, index) if ":" in a else a, nice_name=friendly)
           for a in addresses]
    return SimpleNamespace(name=name, nice_name=description, index=index, ips=ips)


def test_mac_from_link_local():
    assert netif.mac_from_link_local("fe80::a8bb:ccff:fedd:eeff") == "aabbccddeeff"
    assert netif.mac_from_link_local("fe80::a8bb:ccff:fedd:eeff%23") == "aabbccddeeff"
    assert netif.mac_from_link_local("fe80::1234:5678:9abc:def0") == ""    # random identifier
    assert netif.mac_from_link_local("2001:db8::a8bb:ccff:fedd:eeff") == ""
    assert netif.mac_from_link_local("192.0.2.1") == ""


def test_windows_adapter_by_friendly_name_with_numeric_scope():
    adapters = [
        adapter("{11111111-AAAA}", "Wi-Fi", 7, "192.168.1.5", "fe80::1111:2222:3333:4444"),
        # Windows' own random address first, the MAC-derived one second.
        adapter("{22222222-BBBB}", "awdl0", 23, "fe80::dead:beef:1234:5678",
                "fe80::a8bb:ccff:fedd:eeff"),
    ]
    found = netif.pick(adapters, "awdl0", windows=True)
    assert found.scoped == "fe80::a8bb:ccff:fedd:eeff%23"
    assert (found.index, found.mac) == (23, "aabbccddeeff")
    assert netif.pick(adapters, "awdl1", windows=True) is None
    # The description is not a name to find the adapter by.
    assert netif.pick(adapters, "Wintun Userspace Tunnel", windows=True) is None


def test_adapter_without_link_local_is_not_ready():
    assert netif.pick([adapter("{3}", "awdl0", 9, "169.254.1.1")], "awdl0", windows=True) is None


def test_linux_adapter_by_name():
    found = netif.pick([adapter("awdl0", "awdl0", 4, "fe80::a8bb:ccff:fedd:eeff%awdl0")],
                       "awdl0", windows=False)
    assert found.scoped == "fe80::a8bb:ccff:fedd:eeff%awdl0"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows' Bluetooth LE publisher")
async def test_windows_ble_advertiser_starts_or_explains():
    """CI has no Bluetooth: starting must end in a BleError, not in a crash.
    With Bluetooth it starts; either way the WinRT calls themselves work."""
    from multidrop.backends.airdrop import ble
    adv = ble.advertiser("os26")
    assert adv.company == 0x004C and len(adv.value) == 20
    try:
        assert await adv.start() == "windows"
    except ble.BleError as e:
        assert "BLE advertising unavailable" in str(e)
        assert "No module" not in str(e)        # the API itself must be installed
    finally:
        await adv.stop()
