"""AirDrop backend (protocol side). Needs an AWDL interface (awdl0: on Linux
provided by OWL as root, on Windows by an AWDL radio program, see netif.py);
without it start() fails with a clear message. Everything above the radio is
tested on loopback (tests/test_airdrop_loopback.py).

Based on omdrop-plugin by Brent Kearney (MIT), see THIRD_PARTY_NOTICES.md."""

from __future__ import annotations

import asyncio
import contextlib
import logging
import secrets
import tempfile
import time
from pathlib import Path

import aiohttp

from multidrop.config import Config
from multidrop.core import (Backend, Device, EventHandler, OfferHandler, TransferError,
                            _noop_event)

from . import client, netif
from .server import AirDropServer

log = logging.getLogger(__name__)
WAKE_TIMEOUT = 15.0
WAKE_RETRY = 0.5
APPLE_PORT = 8770           # where iPhones, iPads and Macs listen
KNOCK_CONNECT = 5.0         # then a new try: the pauses between SYNs only get longer


def interface_address(name: str) -> str | None:
    """IPv6 link-local address of an interface with its scope ("fe80::…%awdl0",
    on Windows "fe80::…%<index>"), or None."""
    found = netif.find(name)
    return found.scoped if found else None



def text_file_name(text: str) -> str:
    """"Shopping list.txt" for a text starting with "Shopping list\n…": the
    receiver sees a file (AirDrop knows only files and links), so name it
    after its first line."""
    first = next((line for line in text.splitlines() if line.strip()), "")
    name = "".join(c for c in first if c.isprintable() and c not in '/\\:*?"<>|').strip(" .")
    if len(name) > 40:
        name = name[:40].rsplit(" ", 1)[0] if " " in name[:40] else name[:40]
    return f"{name.strip(' .') or 'Text'}.txt"

class AirDropBackend(Backend):
    name = "airdrop"
    partial_accept = "none"      # one archive for all files

    def __init__(self, config: Config):
        from multidrop.backends.localsend.identity import Identity
        self.config = config
        self.ad = config.airdrop
        state = config.state_dir / "airdrop"
        self.identity = Identity.load_or_create(state, common_name="multidrop")
        id_file = state / "service-id"
        if self.ad.service_id == "mac":
            self.service_id = netif.mac(self.ad.interface)
        elif self.ad.service_id:
            self.service_id = self.ad.service_id
        else:
            if not id_file.exists():
                id_file.write_text(f"{secrets.randbits(48):012x}\n")
            self.service_id = id_file.read_text().strip()
        self.server: AirDropServer | None = None
        self._publisher = None
        self._http: aiohttp.ClientSession | None = None
        self._stopped = False
        self._ble = None
        self._ble_users = 0
        self._ble_starting = asyncio.Lock()
        self._ble_stop: asyncio.Task | None = None   # pending linger stop

    @contextlib.asynccontextmanager
    async def _wake(self):
        """BLE AirDrop advertisement while discovering/sending, so iPhones
        publish themselves; shared by concurrent users. It stays on for
        `ble_linger` seconds after the last user, so back-to-back searches
        keep one advertisement and an iPhone that announces late (2-50 s
        after it first sees it) is still caught by the next search. Failing
        BLE is only a warning (the receiver may be awake anyway)."""
        if not self.ad.ble:
            yield
            return
        self._ble_users += 1
        if self._ble_stop is not None:      # reuse the lingering advertisement
            self._ble_stop.cancel()
            self._ble_stop = None
        try:
            async with self._ble_starting:      # a search and a send at once: one is enough
                if self._ble is None and not self._stopped:
                    self._ble = await self._advertise()
                    if self._stopped:           # stop() came meanwhile and found nothing
                        await self._end_ble()
            yield
        finally:
            self._ble_users -= 1
            if self._ble_users == 0 and self._ble is not None:
                if self.ad.ble_linger > 0 and not self._stopped:
                    self._ble_stop = asyncio.ensure_future(self._stop_ble(self.ad.ble_linger))
                else:
                    await self._end_ble()

    async def _advertise(self):
        """The wake-up advertisement, running; None if Bluetooth cannot do it."""
        from . import ble
        # Some adapters refuse connectable advertisements, e.g. while a
        # Bluetooth mouse is connected; the plain kind may still work.
        for connectable in (True, False) if self.ad.ble_connectable else (False,):
            adv = ble.advertiser(self.ad.ble_shape, connectable)
            try:
                await adv.start()
                return adv
            except (ble.BleError, OSError) as e:
                error = e
            except BaseException:       # cancelled: Bluetooth may have it already
                await adv.stop()
                raise
        log.warning("AirDrop wake-up: %s", error)
        return None

    async def _stop_ble(self, after: float) -> None:
        await asyncio.sleep(after)
        if self._ble_users == 0:
            await self._end_ble()

    async def _end_ble(self) -> None:
        if self._ble is not None:
            ble_adv, self._ble = self._ble, None
            await ble_adv.stop()

    @property
    def port(self) -> int:
        return self.server.port if self.server else self.ad.port

    def _bind(self) -> str:
        if self.ad.bind:
            return self.ad.bind
        addr = interface_address(self.ad.interface)
        if addr is None:
            raise TransferError(
                f"AirDrop: no interface {self.ad.interface} (the AWDL radio is not "
                "running, see docs/AIRDROP.md)")
        return addr

    @property
    def http(self) -> aiohttp.ClientSession:
        if self._http is None:
            self._http = client.session(self.identity.client_ssl_context(), force_close=True)
        return self._http

    async def start(self, on_offer: OfferHandler | None = None,
                    on_event: EventHandler = _noop_event) -> None:
        self._stopped = False
        host = self._bind()
        server = AirDropServer(name=self.config.alias, model=self.ad.model,
                               download_dir=self.config.download_dir, host=host,
                               port=self.ad.port, ssl_context=self.identity.server_ssl_context(),
                               on_offer=on_offer, on_event=on_event)
        await server.start()
        self.server = server
        if self.ad.mdns:
            from .mdns import Publisher
            self._publisher = Publisher(self.ad.mdns_addresses or [host],
                                        interval=self.ad.announce_interval,
                                        burst=self.ad.announce_burst,
                                        gap=self.ad.announce_gap)
            await self._publisher.start(self.service_id, server.port)

    async def stop(self) -> None:
        self._stopped = True
        if self._ble_stop is not None:
            self._ble_stop.cancel()
            self._ble_stop = None
        await self._end_ble()       # whoever still uses it counts itself out
        if self._publisher is not None:
            await self._publisher.stop()
            self._publisher = None
        if self.server is not None:
            await self.server.stop()
            self.server = None
        if self._http is not None:
            await self._http.close()
            self._http = None

    async def discover(self, timeout: float = 4.0) -> list[Device]:
        """Two ways at once: by mDNS, and by asking the radio's peers directly.
        Macs answer over mDNS; what an iPhone says there does not arrive on a
        Linux awdl0 (docs/RESEARCH.md)."""
        addresses = self.ad.mdns_addresses or [self._bind()]
        async with self._wake():
            announced, heard = await asyncio.gather(
                self._browse(timeout, addresses), self._knock(timeout), return_exceptions=True)
        # One way failing must not hide what the other one found.
        both = (announced, heard)
        failed = [r for r in both if isinstance(r, BaseException)]
        announced, heard = ([] if isinstance(r, BaseException) else r for r in both)
        if failed and not announced and not heard:
            raise failed[0]
        for e in failed:
            log.warning("AirDrop: part of the search failed: %s", e)
        known = {(d.address, d.port) for d in announced}
        # Of two addresses of one device, the one the radio heard last comes first.
        rank = {(d.address, d.port): i for i, d in enumerate(heard)}
        return sorted(announced + [d for d in heard if (d.address, d.port) not in known],
                      key=lambda d: (d.name.lower(), rank.get((d.address, d.port), len(rank))))

    async def _browse(self, timeout: float, addresses: list[str]) -> list[Device]:
        """Devices that announce themselves over mDNS."""
        from .mdns import browse
        # Found addresses are link-local: they need our interface's scope.
        scope = None if self.ad.mdns_addresses else addresses[0].partition("%")[2] or None
        found = await browse(timeout, addresses, scope, exclude=self.service_id)

        async def ask(f) -> Device | None:
            try:
                answer = await client.discover(self.http, f.address, f.port)
            except (aiohttp.ClientError, OSError, TransferError, asyncio.TimeoutError) as e:
                log.debug("AirDrop: %s announces itself but does not answer: %r", f.address, e)
                return None
            return Device("airdrop", f.service_id,
                          answer.get("ReceiverComputerName") or f.service_id,
                          f.address, f.port, model=answer.get("ReceiverModelName"),
                          device_type="apple")
        return [d for d in await asyncio.gather(*(ask(f) for f in found)) if d]

    async def _knock(self, timeout: float) -> list[Device]:
        """Apple devices among the peers the radio hears (netif.peers). A phone
        opens its port only some seconds after the Bluetooth wake-up, so every
        peer is tried again until the time is up. The idea is Owly's (DISC-5 in
        its docs/SPEC.md). Those in reach at the end come first."""
        ours = await asyncio.to_thread(netif.find, self.ad.interface)
        if ours is None:
            return []
        tries: dict[str, asyncio.Task] = {}
        peers: list[str] = []
        # Connections of its own, without a limit: silent peers must not keep
        # the phone, or somebody who is sending, waiting for a free one.
        async with client.session(self.identity.client_ssl_context(),
                                  force_close=True, limit=0) as http:
            try:
                async with asyncio.timeout(timeout):
                    while not self._stopped:    # peers come and go
                        peers = await asyncio.to_thread(netif.peers, self.ad.interface)
                        for peer in peers:
                            if peer != ours.address and peer not in tries:
                                log.debug("AirDrop: trying peer %s", peer)
                                tries[peer] = asyncio.ensure_future(
                                    self._knock_at(http, f"{peer}%{ours.scope}"))
                        await asyncio.sleep(WAKE_RETRY)
            except TimeoutError:
                pass
            finally:
                for task in tries.values():
                    task.cancel()
                results = await asyncio.gather(*tries.values(), return_exceptions=True)
        found = {peer: r for peer, r in zip(tries, results, strict=True) if isinstance(r, Device)}
        # Phones change their address. The one that turned up last comes first,
        # and an old one that is gone by now does not count.
        here = [found[peer] for peer in reversed(found) if peer in peers]
        names = {d.name for d in here}
        return here + [d for peer, d in found.items() if peer not in peers and d.name not in names]

    async def _knock_at(self, http: aiohttp.ClientSession, address: str) -> Device | None:
        said = ""
        while True:
            try:
                answer = await client.discover(http, address, APPLE_PORT, KNOCK_CONNECT)
                break
            except (aiohttp.ClientError, OSError, asyncio.TimeoutError) as e:
                if (why := str(e) or repr(e)) != said:      # once, not twice a second
                    said = why
                    log.debug("AirDrop: peer %s: %s", address, why)
                await asyncio.sleep(WAKE_RETRY)
            except TransferError as e:      # awake, and does not want to be found by us
                log.debug("AirDrop: peer %s: %s", address, e)
                return None
        name = answer.get("ReceiverComputerName")
        if not name:                    # "Contacts Only"
            log.debug("AirDrop: peer %s does not show itself to us", address)
            return None
        # The address as the id, not the MAC in it: ids that come over mDNS look
        # like a MAC, and everybody picks theirs freely.
        return Device("airdrop", address, name, address, APPLE_PORT,
                      model=answer.get("ReceiverModelName"), device_type="apple")

    async def resolve(self, address: str, port: int | None = None) -> Device:
        port = port or 8771
        async with self._wake():
            answer = await self._ready(address, port)
        name = answer.get("ReceiverComputerName") or address
        return Device("airdrop", f"{address}:{port}", name, address, port,
                      model=answer.get("ReceiverModelName"), device_type="apple")

    async def _ready(self, address: str, port: int) -> dict:
        """BLE wake-up is asynchronous; retry only the read-only handshake.

        Macs close their listener while asleep, and need time after advertising
        starts. Never retry Ask/Upload automatically: that could send twice.
        """
        deadline = asyncio.get_running_loop().time() + WAKE_TIMEOUT
        while True:
            remaining = deadline - asyncio.get_running_loop().time()
            try:
                async with asyncio.timeout(max(0, remaining)):
                    return await client.discover(self.http, address, port)
            except (aiohttp.ClientError, OSError, TimeoutError) as e:
                if asyncio.get_running_loop().time() >= deadline:
                    raise TransferError(
                        f"AirDrop receiver at {address}:{port} did not wake up; "
                        "open AirDrop on the receiving device and enable Everyone, "
                        f"then search again ({e})") from None
                await asyncio.sleep(min(WAKE_RETRY, max(0, deadline - asyncio.get_running_loop().time())))

    async def send(self, device: Device, paths: list[Path],
                   on_event: EventHandler = _noop_event, text: str | None = None) -> None:
        urls: list[str] = []
        tmp = None
        if text is not None:
            if text.startswith(("http://", "https://")) and not paths:
                urls = [text]
            else:   # AirDrop has no plain-text type: send it as a .txt file
                tmp = tempfile.TemporaryDirectory()
                note = Path(tmp.name) / text_file_name(text)
                note.write_bytes(text.encode())     # as typed, no CRLF on Windows
                paths = [*paths, note]
        begun = time.monotonic()
        try:
            async with self._wake():
                receiver = await self._ready(device.address, device.port)
                log.info("AirDrop: %s answered after %.1f s", device.name,
                         time.monotonic() - begun)
                # sharingd retires the Discover handler after its response.
                # Ask needs a NEW connection; Upload must reuse the Ask one.
                async with client.session(self.identity.client_ssl_context(),
                                          limit=1) as transfer:
                    await client.send(transfer, device.address, device.port,
                                      our_name=self.config.alias, sender_id=self.service_id,
                                      model=self.ad.model, paths=paths, urls=urls,
                                      on_event=on_event,
                                      target=receiver.get("ReceiverComputerName") or device.name)
        finally:
            if tmp is not None:
                tmp.cleanup()


__all__ = ["AirDropBackend"]
