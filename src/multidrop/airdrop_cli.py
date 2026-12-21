"""`multidrop airdrop …`: check, on, off, and a session in the foreground."""

from __future__ import annotations

import asyncio
import json

from multidrop.config import Config
from multidrop.core import TransferError

# Starting a radio may take over the Wi-Fi card and load its firmware.
START_TIMEOUT = 180


async def _check() -> int:
    """Read-only: every radio this system could have, and which one is used."""
    from multidrop import radio
    candidates = radio.radios()
    chosen, probe = await radio.choose(candidates)
    print(json.dumps({"radio": chosen.name if chosen else None, **probe.to_dict(),
                      "all": {r.name: (await r.probe()).to_dict() for r in candidates}},
                     ensure_ascii=False, indent=2))
    return 0 if probe.ready else 1


def _describe(status: dict) -> str:
    if status["state"] != "on":
        return f"AirDrop is off{': ' + status['error'] if status['error'] else ''}"
    note = f"\n{status['note']}" if status["note"] else ""
    return f"AirDrop is on ({status['radio']}){note}"


async def _switch(cfg: Config, on: bool, minutes: int) -> int:
    from multidrop.daemon import socket_path
    from multidrop.daemon.client import DaemonClient
    client = await DaemonClient.connect(socket_path(cfg))
    if client is None:
        raise TransferError("MultiDrop is not running; start it, or use `multidrop airdrop run`")
    async with client:
        print(_describe(await client.post(
            "/api/airdrop", {"on": on, "minutes": minutes}, timeout=START_TIMEOUT)))
    return 0


async def run_session(cfg: Config, minutes: int, open_ui: bool = False) -> None:
    """AirDrop for some minutes, with a daemon of our own in the foreground."""
    from multidrop import daemon
    from multidrop.daemon.client import DaemonClient
    stop, started = asyncio.Event(), asyncio.get_running_loop().create_future()
    server = asyncio.ensure_future(daemon.run(cfg, stop=stop, started=started))
    try:
        await asyncio.wait([server, started], return_when=asyncio.FIRST_COMPLETED)
        if server.done():
            await server
            raise TransferError("MultiDrop stopped before AirDrop could start")
        print("Turning AirDrop on; the Wi-Fi may reconnect …", flush=True)
        async with DaemonClient(daemon.socket_path(cfg)) as client:
            seq = await client.last_seq()
            status = await client.post("/api/airdrop", {"on": True, "minutes": minutes},
                                       timeout=START_TIMEOUT)
            print(f"{_describe(status)} for {minutes} min. Web UI: {started.result()}",
                  flush=True)
            if open_ui:
                daemon.open_ui(started.result())
            async for event in client.events(seq):
                if event["event"] == "airdrop" and event["airdrop"]["state"] == "off":
                    if event["airdrop"]["error"]:
                        raise TransferError(event["airdrop"]["error"])
                    return
    finally:
        # The daemon turns the radio off in its own shutdown: let it finish.
        stop.set()
        await asyncio.gather(server, return_exceptions=True)
        started.cancel()


async def command(args, cfg: Config) -> int:
    if args.airdrop_command == "check":
        return await _check()
    if args.airdrop_command in ("on", "off"):
        return await _switch(cfg, args.airdrop_command == "on", getattr(args, "minutes", 10))
    from multidrop import daemon
    try:
        await run_session(cfg, args.minutes, args.open)
    except daemon.AlreadyRunning:
        raise TransferError("MultiDrop is running already: use `multidrop airdrop on`") from None
    return 0
