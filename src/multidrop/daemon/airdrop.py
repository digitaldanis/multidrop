"""AirDrop on and off in the running daemon.

AirDrop needs the `awdl0` interface, which exists only while a radio is up.
`turn_on()` starts a radio (multidrop.radio) for some minutes and then the
AirDrop backend on its interface; `turn_off()`, the end of the time or a lost
radio undo both. With `airdrop.follow` (default on Windows) the backend also
starts when a program we cannot control brings the interface up by itself.
"""

from __future__ import annotations

import asyncio
import copy
import logging
import time
from typing import TYPE_CHECKING

from multidrop import ports
from multidrop import radio as radios
from multidrop.backends.airdrop import AirDropBackend, netif
from multidrop.config import Config
from multidrop.core import TransferError
from multidrop.wifi_channel import WifiPin

if TYPE_CHECKING:
    from .service import Daemon

log = logging.getLogger(__name__)

INTERVAL = 3.0                  # seconds between looks at the interface
INTERFACE_TIMEOUT = 20.0        # from "radio started" to an interface with an address
LISTEN_TIMEOUT = 5.0            # for an interface that is there but refuses us
MINUTES = (1, 60)
EXTRA_PORTS = 4                 # tried after the configured one if it is taken


class AirDropControl:
    def __init__(self, daemon: Daemon, candidates: list[radios.Radio] | None = None, wifi=WifiPin):
        self.daemon = daemon
        self.config: Config = daemon.config
        self.candidates = radios.radios() if candidates is None else candidates
        self._new_pin = wifi
        self.state = "off"              # off, starting, on, stopping
        self.error = ""                 # why it is off again
        self.note = ""                  # something to know while on
        self.until = 0.0
        self._transferred = 0.0         # when the last transfer was finished
        self.radio: radios.Radio | None = None
        self._pin = None
        self._address = ""              # where the backend listens
        self._attach_error = ""
        self._probe: radios.Probe | None = None
        self._lock = asyncio.Lock()
        self._task: asyncio.Task | None = None

    # -- for the API ------------------------------------------------------

    def status(self) -> dict:
        return {"state": self.state,
                "ready": "airdrop" in self.daemon.backends,     # devices can find us
                "until": self.until or None, "radio": self.radio.name if self.radio else None,
                "error": self.error, "note": self.note,
                "setup": self._probe.to_dict() if self._probe else None}

    async def check(self) -> dict:
        """status() with a fresh look at what this computer can do."""
        if self.state == "off":
            _, self._probe = await radios.choose(self.candidates)
        return self.status()

    async def install(self) -> dict:
        """Set up the radio this computer lacks, then look again."""
        async with self._lock:
            for radio in self.candidates:
                if (await radio.probe()).can_install:
                    await radio.install()
                    break
        return await self.check()

    async def turn_on(self, minutes: int) -> dict:
        if not MINUTES[0] <= minutes <= MINUTES[1]:
            raise ValueError(f"minutes: {MINUTES[0]} to {MINUTES[1]}")
        if self._lock.locked() and self.state in ("starting", "stopping"):
            raise TransferError(f"AirDrop is {self.state}")
        async with self._lock:
            if self.state == "on":
                return self.status()
            self.error = self.note = ""
            self._set("starting")
            try:
                await self._start(minutes)
            except BaseException as e:
                left = await self._stop()
                said = " ".join(filter(None, (str(e) if isinstance(e, TransferError) else "",
                                              left if left != str(e) else "")))
                self._set("off", error=said)
                if left and isinstance(e, TransferError):
                    raise TransferError(said) from e
                raise
            self._set("on")
        return self.status()

    async def turn_off(self, error: str = "") -> dict:
        async with self._lock:
            if self.state == "on":
                self._set("stopping")
                left = await self._stop()
                self._set("off", error=left or error)
        return self.status()

    # -- lifecycle --------------------------------------------------------

    def start(self) -> None:
        self._task = asyncio.ensure_future(self._run())

    async def close(self) -> None:
        if self._task is not None:
            self._task.cancel()
            await asyncio.gather(self._task, return_exceptions=True)
            self._task = None
        await self.turn_off()

    async def _run(self) -> None:
        while True:
            try:
                await self.look()
            except Exception as e:      # keep looking; the radio may come back
                log.debug("AirDrop: %s", e)
            await asyncio.sleep(INTERVAL)

    async def look(self) -> None:
        """One step of the loop: end what is over, follow the interface."""
        if self.state == "on":
            if self._over():
                await self.turn_off()
            elif not await self.radio.alive():
                await self.turn_off(self.radio.ended or "AirDrop ended: the Wi-Fi radio stopped")
            else:
                async with self._lock:
                    if self.state == "on":
                        await self._attach(self._session_config())
        elif self.state == "off" and self.config.airdrop.follow \
                and not any(r.in_charge() for r in self.candidates):
            async with self._lock:
                if self.state == "off":
                    await self._attach(self.config)

    def transferred(self) -> None:
        """A transfer over AirDrop is complete, in either direction."""
        self._transferred = time.monotonic()

    def _busy(self) -> bool:
        """Would turning AirDrop off now cut something short?"""
        daemon = self.daemon
        server = getattr(daemon.backends.get("airdrop"), "server", None)
        return bool(server and server.busy) \
            or any(p.protocol == "airdrop" for p in daemon.offers.values()) \
            or any(j["protocol"] == "airdrop" and j["state"] == "running"
                   for j in daemon.jobs.values())

    def _over(self) -> bool:
        """The time is up (a running transfer may still finish), or what
        AirDrop was turned on for is done and the Wi-Fi is waiting."""
        late = time.time() - self.until
        if late >= 0:
            return late >= self.radio.overtime or not self._busy()
        wait = self.config.airdrop.end_after_transfer
        return bool(wait > 0 and self._transferred and self._probe.keeps_wifi is False
                    and time.monotonic() - self._transferred >= wait and not self._busy())

    # -- radio ------------------------------------------------------------

    async def _start(self, minutes: int) -> None:
        self._attach_error, self._transferred = "", 0.0
        radio, probe = await radios.choose(self.candidates)
        if radio is not None and probe.wrong_channel and self.config.airdrop.switch_channel:
            self._pin = self._new_pin()
            self.note = await self._pin.prepare(minutes) or ""
            probe = await radio.probe()
        self._probe = probe
        if radio is None or not probe.ready:
            raise TransferError(probe.say or "AirDrop is not available on this computer")
        self.radio = radio              # before start(): a half started one is stopped too
        await radio.start(minutes * 60)
        self.until = time.time() + minutes * 60
        cfg = self._session_config()
        begun = time.monotonic()
        while not await self._attach(cfg):
            # A new address may not be usable for a moment (duplicate detection).
            if self._attach_error and time.monotonic() - begun > LISTEN_TIMEOUT:
                raise TransferError(self._attach_error)
            if time.monotonic() - begun > INTERFACE_TIMEOUT:
                raise TransferError(f"{radio.name} started, but {cfg.airdrop.interface} "
                                    "did not come up")
            await asyncio.sleep(0.3)
        log.info("AirDrop on for %d min with %s", minutes, radio.name)

    async def _stop(self) -> str:
        """What the user has to know if the radio did not stop as it should."""
        await self._detach()
        radio, self.radio, self.until, self.note = self.radio, None, 0.0, ""
        pin, self._pin = self._pin, None
        try:
            if radio is not None:
                await radio.stop()
        except TransferError as e:
            log.warning("stopping %s: %s", radio.name, e)
            return str(e)
        finally:
            if pin is not None:
                await pin.restore()
        return ""

    def _session_config(self) -> Config:
        cfg = copy.deepcopy(self.config)
        self.radio.announce(cfg.airdrop)
        return cfg

    def _set(self, state: str, error: str = "") -> None:
        self.state, self.error = state, error
        if error:
            log.warning("AirDrop: %s", error)
        self._changed()

    def _changed(self) -> None:
        status = self.status()
        del status["setup"]             # long, and only of interest when asked for
        self.daemon.emit("airdrop", airdrop=status)

    # -- backend on the interface -------------------------------------------

    async def _attach(self, cfg: Config) -> bool:
        """Make the backend match the interface. True while it is running."""
        backends = self.daemon.backends
        found = await asyncio.to_thread(netif.find, cfg.airdrop.interface)
        if "airdrop" in backends and (found is None or found.scoped != self._address):
            # Gone, or back with another address: the old listener is dead.
            await self._detach()
            self._changed()
        if found is None or "airdrop" in backends:
            return found is not None
        try:
            backend = await self._listen(cfg)
        except (TransferError, OSError) as e:
            if str(e) != self._attach_error:        # once, not every few seconds
                log.warning("AirDrop on %s: %s", found.scoped, e)
                self._attach_error = str(e)
            return False
        self._attach_error, self._address = "", found.scoped
        backends["airdrop"] = backend
        log.info("airdrop listening on port %s (%s)", backend.port, found.scoped)
        if self.state != "starting":
            self._changed()
        return True

    async def _listen(self, cfg: Config) -> AirDropBackend:
        """The backend, started. The radio program may receive AirDrop itself
        on the usual port; ours is announced, so any other one works too."""
        first = cfg.airdrop.port
        for port in range(first, first + (EXTRA_PORTS if first else 0) + 1):
            attempt = copy.deepcopy(cfg)
            attempt.airdrop.port = port
            backend = AirDropBackend(attempt)
            try:
                await backend.start(self.daemon._offer_handler("airdrop"),
                                    self._on_event)
                if port != first:
                    self.note = ("Another program on this PC receives AirDrop too, so iPhones "
                                 "list this PC twice. Turn receiving off there to see it once.")
                return backend
            except BaseException as e:
                await backend.stop()
                taken = isinstance(e, OSError) and (ports.in_use(e) or ports.forbidden(e))
                if not taken or port == first + EXTRA_PORTS:
                    raise
        raise AssertionError("unreachable")

    def _on_event(self, event: str, d: dict) -> None:
        if event == "session_done":
            self.transferred()
        self.daemon._event_handler("airdrop")(event, d)

    async def _detach(self) -> None:
        backend = self.daemon.backends.pop("airdrop", None)
        if backend is None:
            return
        try:
            await backend.stop()
        except Exception as e:
            log.debug("stop airdrop: %s", e)
        log.info("airdrop stopped")
