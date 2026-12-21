"""nekodrop's service as the radio: with a fake service, and on Windows over
a real named pipe."""

import asyncio
import json
import sys

import pytest

from multidrop.core import TransferError
from multidrop.radio import cards, nekodrop
from multidrop.radio.nekodrop import NekodropRadio


class Service:
    """Behaves like NekoDropService: a state line for every client, then commands."""

    def __init__(self, **state):
        self.state = {"event": "state", "radio": "off", "mode": "on-demand",
                      "effectiveMode": "on-demand", "card": "Intel AX211",
                      "hardwareId": "PCI\\VEN_8086&DEV_51F0", "detail": "", **state}
        self.commands = []
        self.fails = ""
        self.lag = 0                    # answers until "wake" shows

    def __call__(self, command=None):
        line = json.dumps(self.state).encode() + b"\n"
        if self.lag:
            self.lag -= 1
            if not self.lag:
                self.state.update(radio="on", detail="")
        if command:
            self.commands.append(command["do"])
            if command["do"] == "wake" and self.state["radio"] == "error":
                self.lag = 2 if command.get("retry") else 0     # else it is ignored
            elif command["do"] == "wake":
                self.state.update(radio="error" if self.fails else "on", detail=self.fails)
            elif command["do"] == "stop":
                self.state["radio"] = "off"
        return line


async def test_wake_touch_and_stop():
    service = Service()
    radio = NekodropRadio(service)
    probe = await radio.probe()
    assert probe.ready and probe.card == "Intel AX211" and probe.keeps_wifi is False
    await radio.start(600)
    assert await radio.alive()
    await radio.stop()
    await radio.stop()
    assert service.commands == ["client-open", "wake", "touch", "stop"]
    assert not await radio.alive()


async def test_a_radio_that_was_on_stays_on():
    """nekodrop's own app uses it, or it carries the normal Wi-Fi."""
    service = Service(radio="on")
    radio = NekodropRadio(service)
    await radio.start(600)
    await radio.stop()
    assert service.commands == []


async def test_concurrent_mode_is_never_stopped():
    service = Service(mode="concurrent", effectiveMode="concurrent")
    radio = NekodropRadio(service)
    assert (await radio.probe()).keeps_wifi
    await radio.start(600)
    await radio.stop()
    assert "stop" not in service.commands


async def test_errors_are_told():
    service = Service()
    service.fails = "firmware did not boot"
    with pytest.raises(TransferError, match="firmware did not boot"):
        await NekodropRadio(service).start(60)
    assert "switched off" in (await NekodropRadio(Service(mode="off")).probe()).say
    assert "no Wi-Fi card" in (await NekodropRadio(Service(hardwareId=None)).probe()).say
    probe = await NekodropRadio(lambda command: b"hello\n").probe()
    assert probe.installed and not probe.ready


async def test_an_old_error_can_be_retried():
    service = Service(radio="error", detail="card was busy")
    radio = NekodropRadio(service)
    assert (await radio.probe()).ready
    await radio.start(60)
    assert await radio.alive()


async def test_not_installed_names_the_card(monkeypatch):
    def nobody(command):
        raise FileNotFoundError(nekodrop.PIPE)
    monkeypatch.setattr(cards, "list_cards", lambda: cards.parse_cards(CARDS))
    probe = await NekodropRadio(nobody).probe()
    assert not probe.installed and probe.url and "Intel(R) Wi-Fi 6E AX211" in probe.say
    with pytest.raises(TransferError):
        await NekodropRadio(nobody).start(60)


CARDS = json.dumps([
    {"FriendlyName": "Realtek PCIe GbE Family Controller",
     "InstanceId": r"PCI\VEN_10EC&DEV_8168&SUBSYS_12345678&REV_15\01"},
    {"FriendlyName": "WireGuard Tunnel", "InstanceId": r"SWD\WINTUN\{ABC}"},
    {"FriendlyName": "Intel(R) Wi-Fi 6E AX211 160MHz",
     "InstanceId": r"PCI\VEN_8086&DEV_51F0&SUBSYS_00948086&REV_01\3"},
])


def test_cards():
    found = cards.parse_cards(CARDS)
    assert [(c["id"], c["supported"]) for c in found] == [
        ("pci:10ec:8168", False), ("pci:8086:51f0", True)]
    assert cards.missing_radio(found).keeps_wifi
    one = json.dumps({"FriendlyName": "Qualcomm FastConnect 7800 Wi-Fi",
                      "InstanceId": r"PCI\VEN_17CB&DEV_1107&SUBSYS_1\4"})
    probe = cards.missing_radio(cards.parse_cards(one))
    assert "Qualcomm" in probe.say and "LocalSend" in probe.say and not probe.url
    assert cards.parse_cards("") == [] and cards.parse_cards("not json") == []
    assert "no Wi-Fi card" in cards.missing_radio([]).say


@pytest.mark.skipif(sys.platform != "win32", reason="named pipes")
async def test_over_a_real_pipe(monkeypatch):
    path = r"\\.\pipe\multidrop-test-nekodrop"
    received = asyncio.Queue()

    class Server(asyncio.StreamReaderProtocol):
        def __init__(self):
            reader = asyncio.StreamReader()
            super().__init__(reader, self.serve)

        async def serve(self, reader, writer):
            writer.write(json.dumps({"radio": "on", "hardwareId": "x", "card": "Test",
                                     "scan": "x" * 100_000}).encode() + b"\n")
            while line := await reader.readline():
                received.put_nowait(json.loads(line))
            writer.close()

    [server] = await asyncio.get_running_loop().start_serving_pipe(Server, path)
    monkeypatch.setattr(nekodrop, "PIPE", path)
    monkeypatch.setattr(nekodrop._open_pipe, "__defaults__", (path,))
    try:
        # CI runs as an administrator, who owns the pipe: accepted.
        assert (await NekodropRadio().probe()).card == "Test"
        assert await NekodropRadio().alive()
        assert (await asyncio.wait_for(received.get(), 5)) == {"do": "touch"}
        monkeypatch.setattr(nekodrop, "_owned_by_system", lambda handle: False)
        probe = await NekodropRadio().probe()
        assert not probe.ready and "does not belong" in probe.say
    finally:
        server.close()
