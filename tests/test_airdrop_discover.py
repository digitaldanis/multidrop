"""Finding iPhones that never answer over mDNS: by asking the radio's peers."""

import asyncio
import gzip
import plistlib
import socket
import struct
import sys
from types import SimpleNamespace

import aiohttp
import pytest
from aiohttp import web
from conftest import free_port

from multidrop import cli
from multidrop.backends import airdrop
from multidrop.backends.airdrop import AirDropBackend, client, netif
from multidrop.core import Device, TransferError
from multidrop.daemon.service import DEVICE_TTL, Daemon

PHONE, OTHER, OURS = "fe80::a8bb:ccff:fedd:eeff", "fe80::1", "fe80::2"
linux_only = pytest.mark.skipif(sys.platform != "linux", reason="netlink")


@pytest.fixture
async def pc(make_config):
    backend = AirDropBackend(make_config("pc"))
    yield backend
    await backend.stop()


@pytest.fixture
def radio(monkeypatch):
    """awdl0 with PHONE and OTHER in reach. `answers`: what a peer says to
    /Discover, used up one by one, the last one stays. `asked`: who was asked."""
    answers, asked = {PHONE: [{"ReceiverComputerName": "iPhone"}], OTHER: [{}]}, []
    monkeypatch.setattr(netif, "find", lambda name: netif.Interface(name, 7, OURS, "awdl0", ""))
    monkeypatch.setattr(netif, "peers", lambda name: [OURS, *answers])
    monkeypatch.setattr(airdrop, "WAKE_RETRY", 0.02)

    async def discover(http, host, port, connect=None):
        asked.append((host, port))
        todo = answers[host.partition("%")[0]]
        answer = todo.pop(0) if len(todo) > 1 else todo[0]
        if isinstance(answer, Exception):
            raise answer
        return answer
    monkeypatch.setattr(client, "discover", discover)
    return SimpleNamespace(answers=answers, asked=asked)


# --- the kernel's neighbour table ---

def attribute(name, value):
    return struct.pack("=HH", 4 + len(value), name) + value + bytes(-len(value) % 4)


def neighbour(address, index=7, state=0x80, lladdr=b"\xaa\xbb\xcc\xdd\xee\xff", kind=28):
    family = socket.AF_INET6 if ":" in address else socket.AF_INET
    body = netif.NDMSG.pack(family, index, state, 0, 1)
    body += attribute(netif.NDA_DST, socket.inet_pton(family, address))
    if lladdr:
        body += attribute(netif.NDA_LLADDR, lladdr)
    return netif.NLMSG.pack(netif.NLMSG.size + len(body), kind, 2, 1, 0) + body


END = netif.NLMSG.pack(20, netif.NLMSG_DONE, 2, 1, 0) + bytes(4)


def test_neighbours_only_reachable_link_locals_on_this_interface():
    data = b"".join([
        neighbour(PHONE), neighbour(OTHER, state=0x02),
        neighbour("fe80::3", index=8), neighbour("2001:db8::1"), neighbour("192.0.2.1"),
        neighbour("fe80::4", state=0x20), neighbour("fe80::5", state=0x01),
        neighbour("fe80::6", state=0x40), neighbour("fe80::7", lladdr=b""),
        neighbour("fe80::8", kind=29)])
    assert netif.neighbours(data, 7) == ([PHONE, OTHER], False)
    assert netif.neighbours(data + END, 7) == ([PHONE, OTHER], True)
    assert netif.neighbours(neighbour(PHONE) + END + neighbour(OTHER), 7) == ([PHONE], True)


def test_neighbours_survives_broken_messages():
    good = neighbour(PHONE)
    for cut in range(len(good)):
        netif.neighbours(good[:cut], 7)
    zero = netif.NLMSG.pack(0, 28, 0, 0, 0)
    assert netif.neighbours(zero + good, 7) == ([], True)       # no endless loop
    broken = bytearray(good)
    broken[netif.NLMSG.size + netif.NDMSG.size] = 0             # attribute of length 0
    assert netif.neighbours(bytes(broken), 7) == ([], False)


@linux_only
def test_peers_asks_the_kernel():
    assert netif.peers("no-such-if0") == []
    assert isinstance(netif.peers("lo"), list)


def test_peers_only_on_linux(monkeypatch):
    monkeypatch.setattr(sys, "platform", "win32")
    assert netif.peers("lo") == []


# --- asking them ---

async def test_sleeping_phone_is_asked_until_it_answers(pc, radio):
    refused = aiohttp.ClientConnectionError("refused")
    radio.answers[PHONE] = [refused, asyncio.TimeoutError(), refused, {
        "ReceiverComputerName": "iPhone", "ReceiverModelName": "iPhone17,1"}]
    found = await pc._knock(0.5)
    assert found == [Device("airdrop", f"{PHONE}%awdl0", "iPhone", f"{PHONE}%awdl0", 8770,
                            model="iPhone17,1", device_type="apple")]
    assert radio.asked.count((f"{PHONE}%awdl0", 8770)) == 4           # and then left alone
    assert radio.asked.count((f"{OTHER}%awdl0", 8770)) == 1           # no name: Contacts Only
    assert not [a for a in radio.asked if a[0].startswith(OURS + "%")]


async def test_refusing_and_silent_peers_are_not_listed(pc, radio):
    radio.answers[PHONE] = [TransferError("/Discover: HTTP 401")]
    radio.answers[OTHER] = [OSError("no route")]
    assert await pc._knock(0.3) == []
    assert radio.asked.count((f"{PHONE}%awdl0", 8770)) == 1
    assert radio.asked.count((f"{OTHER}%awdl0", 8770)) > 3


async def test_phone_that_comes_into_reach_during_the_search(pc, radio, monkeypatch):
    calls = []

    def peers(name):
        calls.append(name)
        return [PHONE] if len(calls) > 4 else []
    monkeypatch.setattr(netif, "peers", peers)
    assert [d.name for d in await pc._knock(0.5)] == ["iPhone"]


async def test_nothing_to_ask_without_the_interface(pc, radio, monkeypatch):
    monkeypatch.setattr(netif, "find", lambda name: None)
    assert await pc._knock(5) == [] and not radio.asked


@pytest.fixture
async def mac(make_config, monkeypatch):
    """A real receiver, not started yet, on the port that iPhones use."""
    monkeypatch.setattr(airdrop, "WAKE_RETRY", 0.05)
    cfg = make_config("Mac")
    cfg.airdrop.bind, cfg.airdrop.port, cfg.airdrop.mdns = "127.0.0.1", free_port(), False
    monkeypatch.setattr(airdrop, "APPLE_PORT", cfg.airdrop.port)
    backend = AirDropBackend(cfg)
    yield backend
    await backend.stop()


async def nobody(offer):
    return set()


async def test_real_receiver_that_starts_late(pc, mac):
    waiting = asyncio.ensure_future(pc._knock_at(pc.http, "127.0.0.1"))
    await asyncio.sleep(0.3)
    assert not waiting.done()
    await mac.start(nobody)
    assert (await asyncio.wait_for(waiting, 10)).name == "Mac"


async def test_turning_airdrop_off_ends_the_search(pc, radio):
    radio.answers[PHONE] = [OSError("refused")]
    search = asyncio.ensure_future(pc._knock(30))
    await asyncio.sleep(0.2)
    await pc.stop()
    assert await asyncio.wait_for(search, 5) == []
    asked = len(radio.asked)
    await asyncio.sleep(0.1)
    assert len(radio.asked) == asked and pc._http is None


async def test_phone_that_changes_its_address_during_the_search(pc, radio, monkeypatch):
    answer = {"ReceiverComputerName": "iPhone"}
    radio.answers.update({PHONE: [answer], OTHER: [answer], "fe80::9": [
        {"ReceiverComputerName": "iPad"}]})
    scans = []

    def peers(name):        # PHONE becomes OTHER, and the iPad falls asleep again
        scans.append(name)
        return [PHONE, "fe80::9"] if len(scans) < 4 else [OTHER]
    monkeypatch.setattr(netif, "peers", peers)
    assert [(d.name, d.address) for d in await pc._knock(0.5)] == [
        ("iPhone", f"{OTHER}%awdl0"), ("iPad", "fe80::9%awdl0")]


async def test_the_address_that_turned_up_last_comes_first(pc, radio, monkeypatch):
    radio.answers[OTHER] = [{"ReceiverComputerName": "iPhone"}]
    scans = []

    def peers(name):        # the old address stays in the radio's list for a while
        scans.append(name)
        return [PHONE] if len(scans) < 4 else [PHONE, OTHER]
    monkeypatch.setattr(netif, "peers", peers)
    assert [d.address for d in await pc._knock(0.5)] == [f"{OTHER}%awdl0", f"{PHONE}%awdl0"]


async def test_silent_peers_do_not_use_up_the_connections(pc, radio, monkeypatch):
    seen = set()

    async def discover(http, host, port, connect=None):
        seen.add((http, http.connector.limit))
        return {}
    monkeypatch.setattr(client, "discover", discover)
    await pc._knock(0.1)
    [(http, limit)] = seen
    assert limit == 0 and http is not pc._http and http.closed


# --- what strangers may answer ---

@pytest.fixture
async def stranger(pc):
    """Answers /Discover with whatever the test puts into `body`."""
    reply = SimpleNamespace(body=b"", headers={}, status=200, paths=[])

    async def answer(request):
        reply.asked = dict(request.headers)
        reply.paths.append(request.path)
        return web.Response(body=reply.body, headers=reply.headers, status=reply.status)
    app = web.Application()
    app.router.add_post("/{path:.*}", answer)
    runner = web.AppRunner(app)
    await runner.setup()
    port = free_port()
    await web.TCPSite(runner, "127.0.0.1", port,
                      ssl_context=pc.identity.server_ssl_context()).start()
    reply.discover = lambda: client.discover(pc.http, "127.0.0.1", port)
    yield reply
    await runner.cleanup()


async def test_a_small_answer_cannot_become_a_huge_one(stranger):
    stranger.body = gzip.compress(bytes(50_000_000))
    stranger.headers = {"Content-Encoding": "gzip"}
    assert (await stranger.discover())["ReceiverComputerName"] is None
    assert stranger.asked["Accept-Encoding"] == "identity"
    stranger.body, stranger.headers = bytes(client.MAX_ANSWER + 1), {}
    with pytest.raises(TransferError, match="too long"):
        await stranger.discover()


async def test_nobody_sends_us_somewhere_else(stranger):
    stranger.status, stranger.headers = 307, {"Location": "/router/reboot"}
    with pytest.raises(TransferError, match="HTTP 307"):
        await stranger.discover()
    assert stranger.paths == ["/Discover"]


async def test_only_text_is_a_name(stranger):
    nested = ["x"]
    for _ in range(40):         # 2^40 entries if anybody writes it out
        nested = [nested, nested]
    stranger.body = plistlib.dumps({"ReceiverComputerName": nested, "ReceiverModelName": b"\0\1",
                                    "Other": 1}, fmt=plistlib.FMT_BINARY)
    assert await stranger.discover() == {
        "ReceiverComputerName": None, "ReceiverModelName": None, "Other": 1}


@pytest.mark.parametrize("sent, name", [
    ("iPhone de Alex", "iPhone de Alex"), ("Zo\u00eb\u2019s iPhone \U0001f468\u200d\U0001f467",) * 2,
    ("iPhone\u00a0de\nAlex ", "iPhone de Alex"), ("\x1b[2J\x1b]0;x\x07Mac", "[2J]0;xMac"),
    ("a\u202egpj.exe", "agpj.exe"), ("x" * 5000, "x" * 100), ("\n\x00", None), ("", None),
    (7, None)])
def test_names_are_fit_to_show(sent, name):
    assert client.shown(sent) == name


# --- both ways together ---

def device(name, address, port=8770, service_id="abc"):
    return Device("airdrop", service_id, name, address, port, device_type="apple")


@pytest.fixture
def ways(pc, monkeypatch):
    def set_up(announced, heard):
        async def result(value):
            if isinstance(value, Exception):
                raise value
            return value
        monkeypatch.setattr(pc, "_browse", lambda timeout, addresses: result(announced))
        monkeypatch.setattr(pc, "_knock", lambda timeout: result(heard))
        pc.ad.mdns_addresses = ["127.0.0.1"]
        return pc.discover(1)
    return set_up


async def test_found_both_ways_is_listed_once(ways):
    announced, heard = device("iPhone", PHONE), device("iPhone", PHONE, service_id="aabb")
    assert await ways([announced], [heard]) == [announced]
    ipad = device("iPad", OTHER)
    assert await ways([announced], [heard, ipad]) == [ipad, announced]
    elsewhere = device("iPhone", PHONE, port=8771)      # another program on that machine
    assert await ways([elsewhere], [heard]) == [heard, elsewhere]


async def test_the_new_address_comes_first_even_if_the_old_one_announces_itself(ways):
    old, new = device("iPhone", PHONE), device("iPhone", OTHER, service_id="new")
    heard = [new, device("iPhone", PHONE, service_id="aabb")]
    assert await ways([old], heard) == [new, old]


async def test_one_way_failing_does_not_hide_the_other(ways):
    phone = device("iPhone", PHONE)
    assert await ways(OSError("no multicast"), [phone]) == [phone]
    assert await ways([phone], OSError("no radio")) == [phone]
    with pytest.raises(OSError, match="no multicast"):
        await ways(OSError("no multicast"), [])
    with pytest.raises(OSError, match="no radio"):
        await ways([], OSError("no radio"))


def targets(daemon):
    return [(g["name"], [(t["id"], t["address"]) for t in g["targets"]])
            for g in daemon.device_groups()]


def test_one_receiver_under_two_ids_is_listed_once(make_config):
    """Found by mDNS now and by its radio address then: the key somebody got
    from an earlier list still works, for as long as the device is there."""
    d = Daemon(make_config("pc"), backends=[])
    by_mdns, by_radio = device("Mac", PHONE, service_id="3fa9"), device("Mac", PHONE, service_id="aabb")
    d._merge([by_mdns], now=1.0)
    for now in (50.0, 100.0, 150.0):
        d._merge([by_radio], now=now)
        assert targets(d) == [("Mac", [("3fa9", PHONE)])]
    assert d.devices["airdrop:3fa9"].address == PHONE and "airdrop:aabb" in d.devices
    d._merge([device("Renamed", PHONE, service_id="aabb")], now=151.0)
    assert targets(d) == [("Renamed", [("3fa9", PHONE)])]
    d._merge([], now=151.0 + DEVICE_TTL + 1)
    assert not d.devices


def test_an_expired_key_does_not_come_back_for_somebody_else(make_config):
    d = Daemon(make_config("pc"), backends=[])
    d._merge([device("Mac", PHONE, service_id="gone")], now=1.0)
    d._merge([device("Stranger", PHONE, service_id="new")], now=1.0 + DEVICE_TTL + 1)
    assert list(d.devices) == ["airdrop:new"]


def test_both_addresses_in_one_search(make_config):
    d = Daemon(make_config("pc"), backends=[])
    old, new = device("iPhone", PHONE, service_id="old"), device("iPhone", OTHER, service_id="new")
    d._merge([old], now=1.0)
    d._merge([new, old], now=2.0)
    assert targets(d) == [("iPhone", [("new", OTHER), ("old", PHONE)])]


def test_the_old_address_under_two_ids(make_config):
    """The id shown stays the one known first, whichever way finds the device,
    and does not keep the old address in front of the new one."""
    d = Daemon(make_config("pc"), backends=[])
    announced, heard = device("Mac", PHONE, service_id="mdns"), device("Mac", PHONE)
    for now, found in enumerate([announced, heard, announced, heard, heard], 1):
        d._merge([found], now=float(now))
        assert targets(d) == [("Mac", [("mdns", PHONE)])]
    d._merge([device("Mac", OTHER, service_id="new"), heard], now=9.0)
    assert targets(d) == [("Mac", [("new", OTHER), ("mdns", PHONE)])]


def test_the_address_heard_last_comes_first(make_config):
    d = Daemon(make_config("pc"), backends=[])
    d._merge([device("iPhone", PHONE, service_id="old")], now=1.0)
    d._merge([device("iPhone", OTHER, service_id="new")], now=2.0)
    assert targets(d) == [("iPhone", [("new", OTHER), ("old", PHONE)])]
    pixel = Device("quickshare", "q", "iPhone", "10.0.0.5", 4000)
    d._merge([pixel], now=3.0)
    d.config.prefer = ["airdrop", "quickshare"]                 # still decides first
    assert [t[0] for t in targets(d)[0][1]] == ["new", "old", "q"]


@pytest.mark.parametrize("argv, seconds", [
    (["devices"], 4.0), (["devices", "--via", "airdrop"], 12.0),
    (["devices", "--via", "airdrop", "--timeout", "60"], 60.0),
    (["send", "--via", "airdrop", "--to", "iPhone", "x"], 12.0),
    (["send", "--to", "Pixel", "x"], 4.0)])
def test_cli_gives_airdrop_more_time(monkeypatch, make_config, argv, seconds):
    seen = []

    async def dispatch(args, cfg):
        seen.append(args.timeout)
        return 0
    monkeypatch.setattr(cli, "_dispatch", dispatch)
    monkeypatch.setattr(cli, "_load_config", lambda args: make_config("pc"))
    assert cli.main(argv) == 0 and seen == [seconds]
