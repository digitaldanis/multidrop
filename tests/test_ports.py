"""Ports that cannot be had: taken, or blocked by Windows (WinError 10013)."""

import asyncio
import ctypes
import errno
import os
import socket
import subprocess
import sys

import pytest

from multidrop import ports
from multidrop.backends.localsend import LocalSendBackend, discovery
from multidrop.daemon.service import Daemon


async def _bind(refuse: dict, tried: list, port: int) -> int:
    tried.append(port)
    if port in refuse:
        raise OSError(refuse[port], "no")
    return port or 50000


@pytest.mark.parametrize("code", [errno.EACCES, 10013, errno.EADDRINUSE, 10048])
async def test_spare_port_then_any(code):
    tried = []
    assert await ports.listen(lambda p: _bind({53317: code}, tried, p), 53317, "x") == 43317
    refuse = {53317: code, 43317: code}
    assert await ports.listen(lambda p: _bind(refuse, tried, p), 53317, "x") == 50000
    assert tried == [53317, 43317, 53317, 43317, 0]


async def test_other_errors_are_not_hidden():
    for refuse, port, share in (({53317: errno.EADDRNOTAVAIL}, 53317, True),
                                ({53317: errno.EADDRINUSE}, 53317, False),
                                ({0: errno.EACCES}, 0, True)):
        tried = []
        with pytest.raises(OSError):
            await ports.listen(lambda p, r=refuse, t=tried: _bind(r, t, p), port, "x",
                               share=share)
        assert tried == [port]


def test_spares_are_valid_and_outside_the_blocked_range():
    for port in (80, 8771, 20000, 20001, 53317, 53318, 53319, 53320, 65535):
        assert 0 < ports.spare(port) < 65536
    for port in (53317, 53318, 53319, 53320):
        assert ports.spare(port) < 49152


@pytest.fixture
def block(monkeypatch):
    """Pretend the system blocks ports, for TCP and UDP."""
    blocked = set()
    real_server, real_bind = asyncio.base_events.BaseEventLoop.create_server, socket.socket.bind

    async def create_server(self, factory, host=None, port=None, **kw):
        if port in blocked:
            raise PermissionError(errno.EACCES, "winerror 10013")
        return await real_server(self, factory, host, port, **kw)

    class Socket(socket.socket):
        def bind(self, address):
            if address[1] in blocked:
                raise PermissionError(errno.EACCES, "winerror 10013")
            return real_bind(self, address)
    monkeypatch.setattr(asyncio.base_events.BaseEventLoop, "create_server", create_server)
    monkeypatch.setattr(discovery.socket, "socket", Socket)
    return blocked


def _all_local(cfg):
    cfg.localsend.bind = cfg.quickshare.bind = "127.0.0.1"
    cfg.quickshare.mdns = False
    return cfg


async def test_starts_with_every_port_blocked(block, make_config):
    """The reported crash: "no protocol could be started: [winerror 10013]"."""
    cfg = _all_local(make_config("winpc"))
    cfg.localsend.port, cfg.quickshare.port = 53317, 53318
    cfg.localsend.multicast_port = 53317
    block.update({53317, 53318})
    d = Daemon(cfg)
    await d.start()
    try:
        used = {n: p["port"] for n, p in d.status()["protocols"].items()}
        assert set(used) == {"localsend", "quickshare"}
        assert not set(used.values()) & {0, 53317, 53318}
        assert d.backends["localsend"].info()["port"] == used["localsend"]   # what peers hear
        assert d.backends["localsend"].discovery.deaf
    finally:
        await d.stop()


async def test_finds_and_is_found_without_the_multicast_port(block, make_config, monkeypatch):
    """Deaf for multicast: others answer our announcements over HTTP."""
    monkeypatch.setattr("multidrop.backends.localsend.DEAF_INTERVAL", 0.2)
    pc, phone = (LocalSendBackend(make_config(n)) for n in ("pc", "phone"))
    await phone.start()
    block.add(pc.ls.multicast_port)
    await pc.start()
    try:
        assert pc.discovery.deaf and not phone.discovery.deaf
        for _ in range(50):
            await asyncio.sleep(0.1)
            if pc.peers and phone.peers:
                break
        assert [d.name for d in pc.peers.values()] == ["phone"]
        assert [(d.name, d.port) for d in phone.peers.values()] == [("pc", pc.port)]
        phone.peers.clear()                     # opened again later
        await asyncio.sleep(1)
        assert [d.name for d in phone.peers.values()] == ["pc"]
    finally:
        await pc.stop()
        await phone.stop()


def test_old_firewall_rule_does_not_cover_the_spare_port(monkeypatch):
    from multidrop import winshell
    out = "Rule Name: MultiDrop\nLocalPort:      53317,53318,53320\n"
    monkeypatch.setattr(winshell, "_run",
                        lambda args: subprocess.CompletedProcess(args, 0, out, ""))
    assert winshell.firewall_rule_present(tcp=[53317, 53318])
    assert not winshell.firewall_rule_present(tcp=[43317, 53318])


def test_start_failure_is_a_message_not_a_traceback(monkeypatch, tmp_path):
    from multidrop import windows
    shown = []
    monkeypatch.setenv("XDG_RUNTIME_DIR", str(tmp_path / "rt"))
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
    monkeypatch.setattr(windows, "_error_box", shown.append)

    def start(self, timeout=30):
        raise RuntimeError("no protocol could be started")
    monkeypatch.setattr(windows.Service, "start", start)
    assert windows.main([]) == 1
    assert len(shown) == 1 and "no protocol could be started" in shown[0]
    assert windows.main(["--selftest"]) == 1    # nobody there to click it away
    assert len(shown) == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows port reservations")
async def test_real_windows_reservation(make_config):
    """Reserve our ports the way Hyper-V's NAT does and start anyway."""
    api, first, count = ctypes.windll.iphlpapi, socket.htons(53317), 4
    tokens = []
    for kind in ("Tcp", "Udp"):
        token = ctypes.c_ulonglong()
        r = getattr(api, f"CreatePersistent{kind}PortReservation")(
            first, count, ctypes.byref(token))
        if r == 5:
            pytest.skip("needs admin rights")
        assert r == 0, f"{kind}: error {r}"
        tokens.append(kind)
    try:
        with socket.socket() as s, pytest.raises(PermissionError) as e:
            s.bind(("0.0.0.0", 53317))
        assert e.value.winerror == 10013        # exactly the reported error
        cfg = make_config("winpc")
        cfg.localsend.port, cfg.quickshare.port = 53317, 53318
        cfg.localsend.multicast_port = 53317
        cfg.localsend.bind = cfg.quickshare.bind = "0.0.0.0"
        cfg.quickshare.mdns = False
        d = Daemon(cfg)
        await d.start()
        try:
            assert d.status()["protocols"] == {"localsend": {"port": 43317},
                                               "quickshare": {"port": 43318}}
        finally:
            await d.stop()
    finally:
        for kind in tokens:
            getattr(api, f"DeletePersistent{kind}PortReservation")(first, count)


@pytest.mark.skipif(sys.platform != "win32" or not os.environ.get("CI"),
                    reason="changes the Windows Firewall")
def test_real_firewall_rule_is_read_back():
    from multidrop import windows, winshell
    from multidrop.config import Config
    try:
        assert windows.NetworkAccess(Config()).allow() == 0
        assert winshell.firewall_rule_present(airdrop=True)
        for used in ([53317, 53318], [43317, 43318], [53317, 43318]):
            assert windows.NetworkAccess(Config(), used=used).status() == {"ok": True}
        assert not winshell.firewall_rule_present(tcp=[53317, 43316])
        assert winshell.allow_network([53317, 53318], [5353]) == 0      # as 0.3.0 left it
        assert windows.NetworkAccess(Config(), used=[53317, 53318]).status()["ok"]
        assert not windows.NetworkAccess(Config(), used=[43317, 43318]).status()["ok"]
    finally:
        for name in (winshell.FIREWALL_RULE, winshell.LINK_LOCAL_RULE):
            winshell._run(["netsh", "advfirewall", "firewall", "delete", "rule", f"name={name}"])
