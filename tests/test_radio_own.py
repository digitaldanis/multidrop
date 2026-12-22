"""MultiDrop's side of its Windows radio service, against a pretended service."""

import asyncio
import threading

import pytest

from multidrop.core import TransferError
from multidrop.radio import own
from multidrop_radio.pipe import Closed
from multidrop_radio.session import Card

CARD = Card(r"PCI\VEN_14C3&DEV_7925&SUBSYS_1\4&1", "mt7925", "MediaTek Wi-Fi 7", "MediaTek, Inc.",
            "oem7.inf", "5.6", True)


class Service:
    """Both the service and the connection to it."""

    def __init__(self):
        self.state, self.error, self.refuses = "off", "", ""
        self.asked, self.closed, self.gone = [], False, False
        self.may_start = threading.Event()
        self.may_start.set()

    def ask(self, message):
        self.asked.append(message)
        if self.gone:
            raise Closed("the connection has ended")
        if message["do"] == "start":
            self.may_start.wait(5)
            if self.refuses:
                return {"ok": False, "error": self.refuses}
            self.state = "on"
        elif message["do"] == "stop":
            self.state = "off"
        return {"ok": True, "state": self.state, "error": self.error}

    def close(self):
        self.closed = True


@pytest.fixture
def service(monkeypatch):
    s = Service()
    monkeypatch.setattr(own.client, "reach", lambda: s)
    monkeypatch.setattr(own.client, "country", lambda: "DE")
    monkeypatch.setattr(own.client, "installed", lambda: True)
    monkeypatch.setattr(own.cards, "find_card", lambda: CARD)
    return s


async def test_from_start_to_stop(service):
    radio = own.OwnRadio()
    probe = await radio.probe()
    assert probe.ready and probe.keeps_wifi is False and probe.card == CARD.name
    await radio.start(600)
    assert service.asked == [{"do": "start", "seconds": 900, "country": "DE"}]
    assert await radio.alive()
    await radio.stop()
    assert service.asked[-1] == {"do": "stop"} and service.closed
    await radio.stop()                                          # nothing left to do
    assert service.asked[-1] == {"do": "stop"} and len(service.asked) == 3


async def test_the_reason_is_passed_on(service):
    radio = own.OwnRadio()
    service.refuses = "The Wi-Fi card is busy."
    with pytest.raises(TransferError, match="busy"):
        await radio.start(600)
    await radio.stop()
    assert service.closed


async def test_an_end_we_did_not_ask_for(service):
    radio = own.OwnRadio()
    await radio.start(600)
    service.state, service.error = "off", "The radio stopped by itself (3)."
    assert not await radio.alive() and "stopped by itself" in radio.ended
    service.gone = True
    assert not await radio.alive() and "answering" in radio.ended
    with pytest.raises(TransferError):
        await radio.stop()
    assert service.closed


async def test_wifi_that_does_not_come_back_is_said(service):
    radio = own.OwnRadio()
    await radio.start(600)
    service.error = "Wi-Fi could not be turned back on."
    with pytest.raises(TransferError, match="turned back on"):
        await radio.stop()


async def test_cancelled_while_starting(service):
    radio = own.OwnRadio()
    service.may_start.clear()
    start = asyncio.ensure_future(radio.start(600))
    await asyncio.sleep(0.05)
    start.cancel()
    with pytest.raises(asyncio.CancelledError):
        await start
    asyncio.get_running_loop().call_later(0.05, service.may_start.set)
    await radio.stop()                                          # waits, then ends it
    assert service.asked[-1] == {"do": "stop"} and service.state == "off" and service.closed


async def test_not_set_up(service, monkeypatch, tmp_path):
    installed = [False]
    monkeypatch.setattr(own.client, "installed", lambda: installed[0])
    monkeypatch.setattr(own.sys, "executable", str(tmp_path / "MultiDrop.exe"))
    radio = own.OwnRadio()
    probe = await radio.probe()                                 # the portable program
    assert not probe.ready and not probe.can_install and probe.url == own.RELEASES
    with pytest.raises(TransferError, match="download page"):
        await radio.install()

    (tmp_path / "radio").mkdir()
    (tmp_path / "radio" / own.SETUP).touch()
    probe = await radio.probe()
    assert probe.can_install and not probe.url and CARD.name in probe.say
    monkeypatch.setattr(own, "_run_as_admin", lambda program: own.CANCELLED)
    with pytest.raises(TransferError, match="permission"):
        await radio.install()
    monkeypatch.setattr(own, "_run_as_admin", lambda program: 20)
    with pytest.raises(TransferError, match="setup.log"):
        await radio.install()

    def run(program):
        installed[0] = True
        return 0
    monkeypatch.setattr(own, "_run_as_admin", run)
    await radio.install()
    assert (await radio.probe()).ready


@pytest.mark.parametrize("other", ["Intel(R) Wi-Fi 7 BE201", ""])
async def test_no_card_for_it(service, monkeypatch, other):
    monkeypatch.setattr(own.cards, "find_card", lambda: None)
    monkeypatch.setattr(own.cards, "other_wifi_card", lambda: other)
    probe = await own.OwnRadio().probe()
    assert not probe.ready and not probe.can_install and not probe.url
    assert other in probe.say and "LocalSend" in probe.say


async def test_a_card_that_is_switched_off(service, monkeypatch):
    from dataclasses import replace
    monkeypatch.setattr(own.cards, "find_card", lambda: replace(CARD, started=False, problem=22))
    probe = await own.OwnRadio().probe()
    assert probe.installed and not probe.ready and "switched off" in probe.say


def test_the_service_takes_the_longest_time_we_ask_for():
    from multidrop.daemon.airdrop import MINUTES
    from multidrop_radio.session import SECONDS
    assert MINUTES[1] * 60 + own.OVERTIME + own.MARGIN <= SECONDS[1]
