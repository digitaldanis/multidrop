"""A multidropd with invented devices and a pretend AirDrop radio, for looking
at the user interfaces and taking screenshots. Nothing reaches the network.

  .venv/bin/python tools/dev/demo_daemon.py DIR

Uses DIR as home and runtime directory, prints the web UI's URL, runs until
its input is closed. Lines on its input: "offer" (an incoming AirDrop request),
"needs-setup" / "ready" (what the AirDrop switch finds).
"""

import asyncio
import os
import sys
import time
from pathlib import Path

root = Path(sys.argv[1]).resolve()
(root / "run").mkdir(parents=True, exist_ok=True, mode=0o700)
os.environ.update(HOME=str(root), XDG_RUNTIME_DIR=str(root / "run"))
for name in ("XDG_CONFIG_HOME", "XDG_DATA_HOME", "XDG_STATE_HOME"):
    os.environ.pop(name, None)

from multidrop import daemon as md  # noqa: E402
from multidrop import radio as radios  # noqa: E402
from multidrop.config import Config  # noqa: E402
from multidrop.core import Device, IncomingOffer, OfferFile  # noqa: E402
from multidrop.daemon import service  # noqa: E402

PHONES = [Device("airdrop", "a1", "Anna’s iPhone", "fe80::1%awdl0", 8771, "iPhone18,1", "apple"),
          Device("quickshare", "q1", "Galaxy S26", "192.0.2.21", 4711, None, "phone"),
          Device("quickshare", "q2", "Pixel 11", "192.0.2.22", 4712, None, "phone"),
          Device("localsend", "l1", "Office PC", "192.0.2.30", 53317, None, "desktop"),
          Device("quickshare", "q3", "Office PC", "192.0.2.30", 53318, None, "laptop")]


class DemoRadio(radios.Radio):
    name = "MultiDrop's AirDrop radio"
    result = radios.Probe(installed=True, ready=True, card="mt7925e", keeps_wifi=True)

    async def probe(self):
        return self.result

    async def start(self, seconds):
        await asyncio.sleep(1)

    async def stop(self):
        await asyncio.sleep(0.3)


class DemoDaemon(service.Daemon):
    def __init__(self, config):
        super().__init__(config)
        self.airdrop.candidates = [DemoRadio()]
        self.airdrop._attach = self._pretend

    async def _pretend(self, cfg):
        return self.airdrop.state in ("starting", "on")

    async def discover(self, timeout=3):
        await asyncio.sleep(1)
        now = time.monotonic()
        for d in PHONES:
            if d.protocol != "airdrop" or self.airdrop.state == "on":
                self.devices[service.device_key(d)] = d
                self._seen[service.device_key(d)] = now
        return list(self.devices.values())


async def commands(daemon: DemoDaemon, stop: asyncio.Event) -> None:
    reader = asyncio.StreamReader()
    await asyncio.get_running_loop().connect_read_pipe(
        lambda: asyncio.StreamReaderProtocol(reader), sys.stdin)
    while line := (await reader.readline()).decode().strip():
        if line == "offer":
            asyncio.ensure_future(daemon._offer_handler("airdrop")(IncomingOffer(
                "airdrop", "Anna’s iPhone", "fe80::1%awdl0",
                [OfferFile("1", "IMG_2041.HEIC", 3_400_000),
                 OfferFile("2", "IMG_2042.MOV", 48_200_000)])))
        elif line == "needs-setup":
            DemoRadio.result = radios.Probe(
                say="The MediaTek Wi-Fi 7 MT7925 in this PC can do AirDrop, but not with Windows' "
                    "driver. MultiDrop brings a small driver of its own for the minutes AirDrop is "
                    "on. To set it up, Windows asks for permission once.",
                can_install=True, card="MediaTek Wi-Fi 7 MT7925", keeps_wifi=False)
        elif line == "ready":
            DemoRadio.result = DemoDaemon.ready
    stop.set()


async def main() -> None:
    cfg = Config()
    cfg.alias = "Danis-PC"
    cfg.localsend.bind = cfg.quickshare.bind = "127.0.0.1"
    cfg.localsend.multicast_interface = "127.0.0.1"
    cfg.localsend.port = cfg.quickshare.port = cfg.daemon.web_port = 0
    cfg.localsend.multicast_port = 53398
    cfg.quickshare.mdns = cfg.quickshare.ble = False
    made: list[DemoDaemon] = []

    def make(config):
        made.append(DemoDaemon(config))
        return made[0]
    md.Daemon = make
    DemoDaemon.ready = DemoRadio.result
    started, stop = asyncio.get_running_loop().create_future(), asyncio.Event()
    server = asyncio.ensure_future(md.run(cfg, notifications=False, started=started, stop=stop))
    print(await started, flush=True)
    await asyncio.gather(server, commands(made[0], stop))


asyncio.run(main())
