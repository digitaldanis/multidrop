"""AirDrop on Windows without a radio: the awdl0 lookup, the card check and
AirDrop following the adapter. The Bluetooth test runs on Windows only."""

import asyncio
import json
import sys
from types import SimpleNamespace

import pytest

from multidrop import airdrop_windows as aw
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


CARDS = json.dumps([
    {"FriendlyName": "Realtek 8852CE WiFi 6E PCI-E NIC",
     "InstanceId": r"PCI\VEN_10EC&DEV_C852&SUBSYS_88521A3B&REV_00\00E04CFFFEC85201"},
    {"FriendlyName": "Realtek PCIe GbE Family Controller",
     "InstanceId": r"PCI\VEN_10EC&DEV_8168&SUBSYS_12345678&REV_15\01"},
    {"FriendlyName": "WireGuard Tunnel", "InstanceId": r"SWD\WINTUN\{ABC}"},
    {"FriendlyName": "USB Wi-Fi", "InstanceId": r"USB\VID_2357&PID_012E\000001"},
])


def test_parse_cards_marks_cards_with_a_radio_program():
    cards = aw.parse_cards(CARDS)
    assert [c["id"] for c in cards] == ["pci:10ec:c852", "pci:10ec:8168", "usb:2357:012e"]
    assert cards[0]["radio"]["program"] == "winawdl"
    assert "radio" not in cards[1]


def test_parse_cards_single_object_and_garbage():
    one = json.dumps({"FriendlyName": "MediaTek Wi-Fi 6 MT7921",
                      "InstanceId": r"PCI\VEN_14C3&DEV_7961&SUBSYS_1\4"})
    assert aw.parse_cards(one)[0]["radio"]["program"] == "mtdrop"
    assert aw.parse_cards("") == [] and aw.parse_cards("not json") == []


def test_probe_says_what_to_do(make_config, monkeypatch):
    cfg = make_config("pc")
    monkeypatch.setattr(netif, "find", lambda name: None)
    result = aw.probe(cfg, aw.parse_cards(CARDS))
    assert result["hardware"] and not result["present"]
    assert "winawdl" in result["say"]
    assert "No card" in aw.probe(cfg, [])["say"]
    up = netif.Interface("awdl0", 23, "fe80::a8bb:ccff:fedd:eeff", "23", "aabbccddeeff")
    monkeypatch.setattr(netif, "find", lambda name: up)
    result = aw.probe(cfg, [])
    assert result["present"] and result["address"] == "fe80::a8bb:ccff:fedd:eeff%23"


async def test_airdrop_follows_the_interface(make_config, monkeypatch):
    """AirDrop starts when the adapter appears and stops when it goes."""
    from multidrop.daemon.service import Daemon
    cfg = make_config("pc")
    cfg.localsend.bind = cfg.quickshare.bind = "127.0.0.1"
    cfg.quickshare.mdns = False
    # Stepped by hand here; `follow` would run the same steps on a timer.
    cfg.airdrop.follow, cfg.airdrop.mdns, cfg.airdrop.ble = False, False, False
    cfg.airdrop.port = 0
    here = {"interface": None}
    monkeypatch.setattr(netif, "find", lambda name: here["interface"])
    d = Daemon(cfg)
    await d.start()
    try:
        await d.follow_airdrop_once()
        assert "airdrop" not in d.backends
        here["interface"] = netif.Interface("awdl0", 1, "::1", "", "aabbccddeeff")
        await d.follow_airdrop_once()
        assert d.status()["protocols"]["airdrop"]["port"]
        first = d.backends["airdrop"]
        await d.follow_airdrop_once()
        assert d.backends["airdrop"] is first              # left alone while it is there
        here["interface"] = None
        await d.follow_airdrop_once()
        assert "airdrop" not in d.backends and first.server is None
        assert [e["event"] for e in d.history if e["event"] == "protocols"] == ["protocols"] * 2
    finally:
        await d.stop()


async def test_follow_runs_by_itself_when_configured(make_config, monkeypatch):
    from multidrop.daemon import service
    cfg = make_config("pc")
    cfg.localsend.bind = cfg.quickshare.bind = "127.0.0.1"
    cfg.quickshare.mdns = False
    cfg.airdrop.follow, cfg.airdrop.mdns, cfg.airdrop.ble = True, False, False
    cfg.airdrop.port = 0
    monkeypatch.setattr(service, "FOLLOW_INTERVAL", 0.05)
    monkeypatch.setattr(netif, "find",
                        lambda name: netif.Interface("awdl0", 1, "::1", "", "aabbccddeeff"))
    d = service.Daemon(cfg)
    await d.start()
    try:
        for _ in range(100):
            if "airdrop" in d.backends:
                break
            await asyncio.sleep(0.05)
        assert "airdrop" in d.backends
    finally:
        await d.stop()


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
