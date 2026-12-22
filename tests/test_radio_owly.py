"""Owly's radio service, with a fake owlyd on a private D-Bus."""

import sys

import pytest

from multidrop.config import AirDropConfig
from multidrop.core import TransferError

if sys.platform != "linux":
    pytest.skip("Owly is Linux only", allow_module_level=True)

from fake_owlyd import FakeOwlyd  # noqa: E402

from multidrop.radio.owly import OwlyRadio  # noqa: E402


@pytest.fixture
async def owlyd(private_bus):
    service = await FakeOwlyd.start(private_bus)
    yield service
    service.bus.disconnect()


async def test_lease_from_start_to_stop(owlyd, private_bus):
    radio = OwlyRadio(private_bus)
    probe = await radio.probe()
    assert probe.ready and probe.keeps_wifi and probe.card == "mt7925e"
    assert not await radio.alive()
    await radio.start(600)
    assert await radio.alive()
    cfg = AirDropConfig()
    radio.announce(cfg)
    assert cfg.mdns and cfg.service_id == "mac"
    assert (cfg.announce_burst, cfg.announce_gap, cfg.announce_interval) == (64, 0.0164, 1.0)
    await radio.stop()
    await radio.stop()
    assert owlyd.calls == [("Acquire", 600), ("Release", 7)]


async def test_a_lost_lease_is_noticed(owlyd, private_bus):
    radio = OwlyRadio(private_bus)
    await radio.start(60)
    owlyd.lease = 0                     # the link was lost, owlyd ended it
    assert not await radio.alive()
    await radio.stop()


async def test_refusal_and_wrong_channel(owlyd, private_bus):
    owlyd.refuse = "omdrop has the radio"
    radio = OwlyRadio(private_bus)
    with pytest.raises(TransferError, match="omdrop has the radio"):
        await radio.start(60)
    await radio.stop()
    assert owlyd.calls == [("Acquire", 60)]
    owlyd.report["missing"] = [{"id": "radio", "say": "Wi-Fi is on channel 36."}]
    probe = await radio.probe()
    assert probe.wrong_channel and not probe.ready and "channel 36" in probe.say


async def test_not_installed(private_bus):
    probe = await OwlyRadio(private_bus).probe()
    assert not probe.installed and "multidrop-radio" in probe.say and probe.url


async def test_no_system_bus():
    probe = await OwlyRadio("unix:path=/nonexistent/bus").probe()
    assert not probe.installed and not probe.ready
