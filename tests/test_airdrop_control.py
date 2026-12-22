"""AirDrop on and off in the running daemon: with a fake radio, and as two
real daemons sending a file to each other over a real network interface."""

import asyncio
import json
import os
import subprocess
import sys
import time

import pytest

from multidrop import radio as radios
from multidrop.backends.airdrop import netif
from multidrop.core import TransferError
from multidrop.daemon.service import Daemon

UP = netif.Interface("awdl0", 1, "::1", "", "aabbccddeeff")


class FakeRadio(radios.Radio):
    name = "Fake"

    def __init__(self, air, **probe):
        self.air = air                  # {"interface": …}, what netif.find sees
        self.result = radios.Probe(**{"installed": True, "ready": True, **probe})
        self.calls = []
        self.error = ""
        self.up = True

    async def probe(self):
        return self.result

    async def start(self, seconds):
        self.calls.append(("start", seconds))
        if self.error:
            raise TransferError(self.error)
        self.air["interface"] = UP

    async def stop(self):
        self.calls.append("stop")
        self.air["interface"] = None

    async def alive(self):
        return self.up

    def announce(self, cfg):
        cfg.mdns = False


@pytest.fixture
async def daemon(make_config, monkeypatch):
    air = {"interface": None}
    monkeypatch.setattr(netif, "find", lambda name: air["interface"])
    cfg = make_config("pc")
    cfg.localsend.bind = cfg.quickshare.bind = "127.0.0.1"
    cfg.quickshare.mdns = False
    cfg.airdrop.mdns, cfg.airdrop.port, cfg.airdrop.follow = False, 0, False
    d = Daemon(cfg)
    d.air, d.fake = air, FakeRadio(air)
    d.airdrop.candidates = [d.fake]
    d.airdrop.start = lambda: None      # stepped by hand with look()
    await d.start()
    yield d
    await d.stop()


def states(d):
    return [e["airdrop"]["state"] for e in d.history if e["event"] == "airdrop"]


async def test_on_and_off(daemon):
    status = await daemon.airdrop.turn_on(10)
    assert status["state"] == "on" and status["ready"] and status["radio"] == "Fake"
    assert daemon.status()["protocols"]["airdrop"]["port"]
    backend = daemon.backends["airdrop"]
    await daemon.airdrop.turn_on(10)                    # already on: nothing happens
    await daemon.airdrop.look()
    assert daemon.backends["airdrop"] is backend
    status = await daemon.airdrop.turn_off()
    assert status["state"] == "off" and not status["ready"] and backend.server is None
    assert daemon.fake.calls == [("start", 600), "stop"]
    assert states(daemon) == ["starting", "on", "stopping", "off"]


async def test_the_time_is_up(daemon):
    await daemon.airdrop.turn_on(1)
    daemon.airdrop.until = 0
    await daemon.airdrop.look()
    assert daemon.airdrop.state == "off" and not daemon.airdrop.error
    assert daemon.fake.calls[-1] == "stop"


async def test_wifi_comes_back_after_the_transfer(daemon):
    """Where AirDrop takes the Wi-Fi away it does not wait for the time to be up."""
    control = daemon.airdrop
    daemon.fake.result = radios.Probe(installed=True, ready=True, keeps_wifi=False)
    await control.turn_on(10)
    await control.look()
    assert control.state == "on"                        # nothing happened yet: it waits
    control._on_event("session_done", {"from": "iPhone", "files": 1})
    await control.look()
    assert control.state == "on"                        # maybe there is a second one
    control._transferred -= daemon.config.airdrop.end_after_transfer
    daemon.jobs["a"] = {"protocol": "airdrop", "state": "running"}
    await control.look()
    assert control.state == "on"                        # there is
    daemon.jobs["a"]["state"] = "done"
    await control.look()
    assert control.state == "off" and not control.error and daemon.fake.calls[-1] == "stop"
    await control.turn_on(10)                           # the old transfer does not count
    await control.look()
    assert control.state == "on"


async def test_a_real_transfer_ends_it(daemon, make_config, tmp_path):
    """Both ways: receiving counts, and so does a job that sent something."""
    from multidrop.backends.airdrop import AirDropBackend
    control = daemon.airdrop
    daemon.config.daemon.accept = "all"
    daemon.config.airdrop.end_after_transfer = 0.1
    daemon.fake.result = radios.Probe(installed=True, ready=True, keeps_wifi=False)
    cfg = make_config("phone")
    cfg.daemon.accept = "all"
    cfg.airdrop.bind, cfg.airdrop.mdns, cfg.airdrop.port = "::1", False, 0
    phone, source = AirDropBackend(cfg), tmp_path / "a.txt"
    source.write_text("hello")

    async def accept(offer):
        return {f.id for f in offer.files}
    await phone.start(accept)
    try:
        for sending in (False, True):
            await control.turn_on(10)
            assert not control._transferred
            if sending:
                await daemon.send({"protocol": "airdrop", "address": "::1", "port": phone.port},
                                  [source])
                while daemon._job_tasks:
                    await asyncio.sleep(0.02)
            else:
                pc = await phone.resolve("::1", daemon.backends["airdrop"].port)
                await phone.send(pc, [source])
            assert control._transferred and control.state == "on"
            await asyncio.sleep(0.15)
            await control.look()
            assert control.state == "off" and not control.error
    finally:
        await phone.stop()


@pytest.mark.parametrize("keeps_wifi,wait", [(True, 15.0), (None, 15.0), (False, 0)])
async def test_it_stays_on_where_nobody_waits_for_wifi(daemon, keeps_wifi, wait):
    daemon.config.airdrop.end_after_transfer = wait
    daemon.fake.result = radios.Probe(installed=True, ready=True, keeps_wifi=keeps_wifi)
    await daemon.airdrop.turn_on(10)
    daemon.airdrop.transferred()
    daemon.airdrop._transferred -= 60
    await daemon.airdrop.look()
    assert daemon.airdrop.state == "on"


async def test_a_running_transfer_may_finish(daemon):
    control = daemon.airdrop
    daemon.fake.overtime = 240
    await control.turn_on(1)
    daemon.jobs["a"] = {"protocol": "airdrop", "state": "running"}
    control.until = time.time() - 100
    await control.look()
    assert control.state == "on"
    control.until = time.time() - 241                   # but not for ever
    await control.look()
    assert control.state == "off"


async def test_what_counts_as_busy(daemon):
    from multidrop.core import IncomingOffer, OfferFile
    control = daemon.airdrop
    await control.turn_on(10)
    server = daemon.backends["airdrop"].server
    assert not control._busy()
    offer = asyncio.ensure_future(daemon._handle_offer(
        "airdrop", IncomingOffer("airdrop", "iPhone", "::1", [OfferFile("0", "a.jpg", 1)])))
    await asyncio.sleep(0)
    assert control._busy()                              # the user is being asked
    daemon.answer(next(iter(daemon.offers)), False)
    await offer
    assert not control._busy()
    now = time.monotonic()
    server._accepted["::1"] = (now + 600, "iPhone", False)
    assert control._busy()                              # accepted, the upload is about to come
    server._accepted["::1"] = (now + 500, "iPhone", False)
    assert not control._busy()                          # it never came
    server._uploads = 1
    assert control._busy()


async def test_a_lost_radio_ends_it(daemon):
    await daemon.airdrop.turn_on(10)
    daemon.fake.up = False
    await daemon.airdrop.look()
    assert daemon.airdrop.state == "off" and "stopped" in daemon.airdrop.error
    assert "airdrop" not in daemon.backends and daemon.fake.calls[-1] == "stop"


async def test_wifi_that_stays_off_is_not_kept_quiet(daemon):
    async def stop():
        raise TransferError("Wi-Fi could not be turned back on.")
    daemon.fake.stop = stop
    await daemon.airdrop.turn_on(10)
    assert "turned back on" in (await daemon.airdrop.turn_off())["error"]
    daemon.fake.error = "no firmware"
    with pytest.raises(TransferError, match="no firmware.*turned back on"):
        await daemon.airdrop.turn_on(10)
    assert daemon.airdrop.state == "off"


async def test_setting_the_radio_up(daemon):
    daemon.fake.result = radios.Probe(can_install=True, say="One permission is missing.")

    async def install():
        daemon.fake.result = radios.Probe(installed=True, ready=True)
    daemon.fake.install = install
    assert (await daemon.airdrop.install())["setup"]["ready"]


async def test_a_failed_start_leaves_nothing_behind(daemon, monkeypatch):
    daemon.fake.error = "firmware missing"
    with pytest.raises(TransferError, match="firmware missing"):
        await daemon.airdrop.turn_on(10)
    assert daemon.airdrop.state == "off" and daemon.airdrop.error == "firmware missing"
    # The radio starts, but the receiver cannot listen: the radio is given back.
    daemon.fake.error = ""
    from multidrop.daemon import airdrop

    async def fail(self, cfg):
        raise OSError("no address")
    monkeypatch.setattr(airdrop, "LISTEN_TIMEOUT", 0.5)
    listen = airdrop.AirDropControl._listen
    monkeypatch.setattr(airdrop.AirDropControl, "_listen", fail)
    with pytest.raises(TransferError, match="no address"):
        await daemon.airdrop.turn_on(10)
    assert daemon.fake.calls[-1] == "stop" and daemon.airdrop.radio is None

    # A new address that only works a moment later is no failure.
    async def soon(self, cfg, tries=[]):  # noqa: B006
        tries.append(1)
        return await (fail(self, cfg) if len(tries) < 2 else listen(self, cfg))
    monkeypatch.setattr(airdrop.AirDropControl, "_listen", soon)
    assert (await daemon.airdrop.turn_on(10))["ready"]


async def test_not_ready_says_why_and_never_starts(daemon):
    daemon.fake.result = radios.Probe(installed=True, say="No Wi-Fi card for this.")
    with pytest.raises(TransferError, match="No Wi-Fi card"):
        await daemon.airdrop.turn_on(10)
    assert daemon.fake.calls == []
    assert (await daemon.airdrop.check())["setup"]["say"] == "No Wi-Fi card for this."
    with pytest.raises(ValueError):
        await daemon.airdrop.turn_on(61)


async def test_the_wifi_moves_only_when_the_channel_is_in_the_way(daemon):
    order = []

    class Pin:
        async def prepare(self, minutes):
            order.append("prepare")
            daemon.fake.result = radios.Probe(installed=True, ready=True)
            return "Wi-Fi temporarily on channel 6"

        async def restore(self):
            order.append(("restore", daemon.fake.calls[-1]))
    daemon.airdrop._new_pin = Pin
    await daemon.airdrop.turn_on(10)
    await daemon.airdrop.turn_off()
    assert order == []
    daemon.fake.result = radios.Probe(installed=True, say="channel 36", wrong_channel=True)
    assert (await daemon.airdrop.turn_on(10))["note"] == "Wi-Fi temporarily on channel 6"
    await daemon.airdrop.turn_off()
    assert order == ["prepare", ("restore", "stop")]        # the radio goes first


async def test_a_taken_port_is_no_problem(daemon):
    """The radio program may receive AirDrop itself on the usual port."""
    other = await asyncio.start_server(lambda r, w: None, "::1", 0)
    port = other.sockets[0].getsockname()[1]
    daemon.config.airdrop.port = port
    try:
        status = await daemon.airdrop.turn_on(10)
        assert daemon.backends["airdrop"].port > port and "twice" in status["note"]
    finally:
        other.close()


async def test_following_an_interface_that_comes_and_goes(daemon):
    daemon.config.airdrop.follow = True
    await daemon.airdrop.look()
    assert "airdrop" not in daemon.backends
    daemon.air["interface"] = UP
    await daemon.airdrop.look()
    first = daemon.backends["airdrop"]
    await daemon.airdrop.look()
    assert daemon.backends["airdrop"] is first and daemon.airdrop.state == "off"
    daemon.air["interface"] = None
    await daemon.airdrop.look()
    assert "airdrop" not in daemon.backends and first.server is None
    assert daemon.fake.calls == []


async def test_only_the_switch_decides_with_a_radio_that_is_always_on(daemon):
    """Owly's shared mode can keep awdl0 up all day: being visible to
    everybody then is still the user's choice, and can be undone."""
    daemon.config.airdrop.follow = True
    daemon.fake.in_charge = lambda: True
    daemon.air["interface"] = UP
    await daemon.airdrop.look()
    assert "airdrop" not in daemon.backends
    assert (await daemon.airdrop.turn_on(5))["ready"]
    assert not (await daemon.airdrop.turn_off())["ready"]
    daemon.air["interface"] = UP
    await daemon.airdrop.look()
    assert "airdrop" not in daemon.backends


async def test_stopping_the_daemon_gives_the_radio_back(daemon):
    await daemon.airdrop.turn_on(10)
    await daemon.airdrop.close()
    assert daemon.fake.calls == [("start", 600), "stop"]


async def test_choose_prefers_what_is_ready():
    air = {}
    missing = FakeRadio(air, installed=False, ready=False, say="install me")
    blocked = FakeRadio(air, ready=False, say="connect to Wi-Fi")
    ready = FakeRadio(air)
    assert (await radios.choose([missing, blocked, ready]))[0] is ready
    assert (await radios.choose([missing, blocked]))[0] is blocked
    chosen, probe = await radios.choose([missing])
    assert chosen is None and probe.say == "install me"
    assert not (await radios.choose([]))[1].ready


# -- API and command line ------------------------------------------------------

@pytest.fixture
def cli_config(make_config, monkeypatch, tmp_path):
    air = {"interface": None}
    fake = FakeRadio(air)
    monkeypatch.setattr(netif, "find", lambda name: air["interface"])
    monkeypatch.setattr(radios, "radios", lambda: [fake])
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "run"))
    cfg = make_config("pc")
    cfg.localsend.enabled = False
    cfg.quickshare.bind, cfg.quickshare.mdns = "127.0.0.1", False
    cfg.airdrop.port, cfg.airdrop.follow = 0, False
    cfg.daemon.web_port, cfg.daemon.notifications = 0, False
    return cfg, fake


async def test_the_api(cli_config):
    from conftest import api_session

    from multidrop.daemon import run
    cfg, fake = cli_config
    started, stop = asyncio.get_running_loop().create_future(), asyncio.Event()
    server = asyncio.ensure_future(run(cfg, started=started, stop=stop))
    await asyncio.wait_for(asyncio.shield(started), 10)
    async with api_session(cfg) as http:
        async def post(body):
            async with http.post("/api/airdrop", json=body) as r:
                return r.status, await r.json()
        async with http.get("/api/airdrop") as r:
            answer = await r.json()
            assert answer["state"] == "off" and answer["setup"]["ready"]
        for bad in ({}, {"on": "yes"}, {"on": True, "minutes": 0}, {"on": True, "minutes": "5"},
                    {"on": True, "minutes": True}):
            assert (await post(bad))[0] == 400
        assert (await post({"on": True, "minutes": 5}))[1]["state"] == "on"
        assert (await post({"on": False}))[1]["state"] == "off"
        fake.error = "the card is gone"
        assert await post({"on": True}) == (409, {"error": "the card is gone"})
    stop.set()
    await asyncio.wait_for(server, 10)


async def test_a_session_in_the_foreground(cli_config, capsys):
    """`multidrop airdrop run`: on, until the radio ends it, and cleaned up."""
    from multidrop import airdrop_cli
    from multidrop.daemon import socket_path
    cfg, fake = cli_config
    session = asyncio.ensure_future(airdrop_cli.run_session(cfg, 5))
    while "start" not in str(fake.calls):
        await asyncio.sleep(0.05)
    await asyncio.sleep(0.3)
    fake.up = False
    with pytest.raises(TransferError, match="radio stopped"):
        await asyncio.wait_for(session, 15)
    assert "AirDrop is on (Fake) for 5 min" in capsys.readouterr().out
    assert fake.calls == [("start", 300), "stop"]
    assert not socket_path(cfg).exists()


async def test_the_switch_on_the_command_line(cli_config, capsys):
    from argparse import Namespace

    from multidrop import airdrop_cli
    from multidrop.daemon import run
    cfg, fake = cli_config
    with pytest.raises(TransferError, match="not running"):
        await airdrop_cli.command(Namespace(airdrop_command="off"), cfg)
    started, stop = asyncio.get_running_loop().create_future(), asyncio.Event()
    server = asyncio.ensure_future(run(cfg, started=started, stop=stop))
    await asyncio.wait_for(asyncio.shield(started), 10)
    assert await airdrop_cli.command(Namespace(airdrop_command="on", minutes=3), cfg) == 0
    assert await airdrop_cli.command(Namespace(airdrop_command="off"), cfg) == 0
    assert capsys.readouterr().out.splitlines() == ["AirDrop is on (Fake)", "AirDrop is off"]
    with pytest.raises(TransferError, match="airdrop on"):
        await airdrop_cli.command(Namespace(airdrop_command="run", minutes=3, open=False), cfg)
    assert await airdrop_cli.command(Namespace(airdrop_command="check"), cfg) == 0
    stop.set()
    await asyncio.wait_for(server, 10)
    assert fake.calls == [("start", 180), "stop"]


# -- on a real network interface ---------------------------------------------

def _real_interface():
    """The first interface with an IPv6 link-local address, by the name the
    system shows: what awdl0 looks like to the operating system."""
    import ifaddr
    for adapter in ifaddr.get_adapters():
        names = {adapter.name, *(getattr(ip, "nice_name", None) for ip in adapter.ips)}
        for name in sorted(n for n in names if n and "oopback" not in n):
            if (found := netif.find(name)) is not None:
                return found
    return None


@pytest.fixture
def interface():
    """In CI only (or with MULTIDROP_TEST_INTERFACE): announces on the network."""
    wanted = os.environ.get("MULTIDROP_TEST_INTERFACE")
    if not wanted and not os.environ.get("CI"):
        pytest.skip("announces on a real network: set MULTIDROP_TEST_INTERFACE")
    found = netif.find(wanted) if wanted else _real_interface()
    if found is None:
        # A Windows runner always has one; not finding it is the bug to catch.
        assert sys.platform != "win32", subprocess.run(
            ["ipconfig", "/all"], capture_output=True, text=True).stdout
        pytest.skip("no interface with a link-local address")
    return found


async def test_two_computers_airdrop_over_a_real_interface(interface, make_config, tmp_path):
    """Everything but the radio: the interface is found by name, the receivers
    listen on its link-local address, find each other over mDNS and send a
    file, as they do on awdl0."""
    class Always(FakeRadio):
        async def start(self, seconds):
            self.calls.append(("start", seconds))

        async def stop(self):
            self.calls.append("stop")

        def announce(self, cfg):
            cfg.mdns = True
    pair = []
    for name in ("Desk", "Laptop"):
        cfg = make_config(name)
        cfg.localsend.bind = cfg.quickshare.bind = "127.0.0.1"
        cfg.quickshare.mdns = False
        cfg.daemon.accept = "all"
        cfg.airdrop.interface, cfg.airdrop.port, cfg.airdrop.follow = interface.name, 0, False
        d = Daemon(cfg)
        d.airdrop.candidates = [Always({})]
        pair.append(d)
    desk, laptop = pair
    source = tmp_path / "Grüße 1.bin"
    source.write_bytes(os.urandom(3_000_000))
    try:
        for d in pair:
            await d.start()
            assert (await d.airdrop.turn_on(5))["ready"]
        found = []
        for _ in range(5):
            found = [d for d in await desk.backends["airdrop"].discover(3) if d.name == "Laptop"]
            if found:
                break
        assert found, "Laptop was not found over mDNS"
        await desk.backends["airdrop"].send(found[0], [source])
        for _ in range(50):
            if any(e["event"] == "session_done" for e in laptop.history):
                break
            await asyncio.sleep(0.1)
        [received] = laptop.config.download_dir.iterdir()
        assert received.name == source.name and received.read_bytes() == source.read_bytes()
    except AssertionError:
        print(json.dumps([list(d.history) for d in pair], default=str, indent=1))
        raise
    finally:
        for d in pair:
            await d.stop()


def test_every_interface_number_works_as_a_scope():
    """Number 25 did not: "%25" is also how URLs write "%"."""
    import socket

    from multidrop.backends.airdrop.client import url_for
    for number in (1, 2, 24, 25, 26, 125, 250, 254, 2525):
        host = url_for(f"fe80::1%{number}", 8770, "/Ask").raw_host      # what aiohttp connects to
        info = socket.getaddrinfo(host, 8770, type=socket.SOCK_STREAM, flags=socket.AI_NUMERICHOST)
        assert info[0][4] == (info[0][4][0], 8770, 0, number)
    assert url_for("192.168.0.7", 8770, "/Ask").raw_host == "192.168.0.7"
    assert url_for("fe80::1%awdl0", 8770, "/Ask").raw_host == "fe80::1%awdl0"
