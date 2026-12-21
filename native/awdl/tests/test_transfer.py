#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""A whole AirDrop transfer through our own radio stack, without a Wi-Fi card.

    sudo python3 test_transfer.py <multidrop-radio> <multidrop-awdl>

Two computers, each a network namespace with nothing but its own `awdl0`:

    MultiDrop A - awdl0 - multidrop-awdl - multidrop-radio
                                                  |  "the air" (UDP)
    MultiDrop B - awdl0 - multidrop-awdl - multidrop-radio

On Windows (as administrator) both are the same computer with two adapters,
`awdl0` and `awdl1`; link-local addresses belong to one adapter, so Windows still
sends the packets out through one and in through the other.

The radios have no hardware, everything above them is what runs in real use:
A finds B by mDNS over AWDL, asks, and sends files, which must arrive intact.
"""

import asyncio
import hashlib
import os
import random
import re
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path

SRC = Path(__file__).resolve().parents[3] / "src"
WINDOWS = sys.platform == "win32"
AIR = {"a": "47101:47102", "b": "47102:47101"}


def config(name: str, folder: Path):
    from multidrop.config import Config
    cfg = Config(alias=name, state_dir=folder / "state", download_dir=folder / "inbox")
    cfg.download_dir.mkdir(parents=True, exist_ok=True)
    cfg.airdrop.ble = False
    cfg.airdrop.interface = os.environ.get("AWDL_INTERFACE", "awdl0")
    return cfg


async def receive(folder: Path) -> None:
    from multidrop.backends.airdrop import AirDropBackend

    async def accept(offer):
        return {f.id for f in offer.files}

    def event(name, details):
        if name == "session_done":
            (folder / "done").touch()

    backend = AirDropBackend(config("Receiver", folder))
    await backend.start(accept, event)
    print("receiver is up on", backend.server.host, backend.port, flush=True)
    await asyncio.Event().wait()


async def send(folder: Path, files: list[Path]) -> None:
    from multidrop.backends.airdrop import AirDropBackend
    backend = AirDropBackend(config("Sender", folder))
    try:
        for attempt in range(5):
            begun = time.monotonic()
            found = await backend.discover(4)
            print(f"search {attempt + 1}: {[d.name for d in found]} "
                  f"after {time.monotonic() - begun:.1f} s", flush=True)
            if found:
                break
        device = next(d for d in found if d.name == "Receiver")
        begun = time.monotonic()
        await backend.send(device, files)
        size = sum(f.stat().st_size for f in files)
        seconds = time.monotonic() - begun
        print(f"{size} bytes in {seconds:.1f} s = {size * 8 / seconds / 1e6:.1f} Mb/s", flush=True)
    finally:
        await backend.stop()


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main(radio: str, awdl: str) -> int:
    folder = Path(tempfile.mkdtemp(prefix="multidrop-air-"))
    running: list[subprocess.Popen] = []
    logs = {}

    def spawn(name: str, *args: str) -> subprocess.Popen:
        logs[name] = folder / f"{name}.log"
        env = {**os.environ, "PYTHONPATH": str(SRC), "PYTHONUTF8": "1",
               "AWDL_INTERFACE": "awdl1" if WINDOWS and name == "receiver" else "awdl0"}
        with logs[name].open("w") as out:
            p = subprocess.Popen(args, stdout=out, stderr=subprocess.STDOUT,
                                 stdin=subprocess.DEVNULL, env=env)
        running.append(p)
        return p

    def inside(side: str, *args: str) -> tuple[str, ...]:
        return args if WINDOWS else ("ip", "netns", "exec", f"multidrop-{side}", *args)

    def python(*args: str) -> tuple[str, ...]:
        return sys.executable, "-u", __file__, *args

    ok = False
    try:
        for side in "ab":
            if WINDOWS:
                sock, adapter = rf"\\.\pipe\multidrop-air-{side}", ("-i", f"awdl{'ab'.index(side)}")
            else:
                subprocess.run(["ip", "netns", "add", f"multidrop-{side}"], check=True)
                subprocess.run([*inside(side, "ip", "link", "set", "lo", "up")], check=True)
                sock, adapter = str(folder / f"{side}.sock"), ()
            spawn(f"radio-{side}", radio, "serve", "--card", "loopback", "--channel", "44",
                  "--air", AIR[side], "--name", sock, "--max-seconds", "180")
            spawn(f"awdl-{side}", *inside(side, awdl, "-c", "44", "-S", "intersect", "-p", sock, *adapter))
        time.sleep(3)
        files = []
        for name, size in (("photo.jpg", 3_000_000), ("Grüße.txt", 30), ("empty", 0)):
            path = folder / name
            path.write_bytes(random.Random(name).randbytes(size))
            files.append(path)
        spawn("receiver", *inside("b", *python("--receive", str(folder / "b"))))
        time.sleep(3)
        sender = spawn("sender", *inside("a", *python("--send", str(folder / "a"), *map(str, files))))
        sender.wait(150)
        time.sleep(3)                   # until the next line with its counters
        for side in "ab":
            frames = re.findall(r"rx action \d+, data (\d+)", logs[f"awdl-{side}"].read_text())
            print(f"awdl-{side} received {frames[-1]} data frames")
        crossed = int(frames[-1]) > 300         # not some shortcut inside the system
        inbox = folder / "b" / "inbox"
        ok = sender.returncode == 0 and crossed and all(
            (inbox / f.name).is_file() and digest(inbox / f.name) == digest(f) for f in files)
    finally:
        for p in reversed(running):
            p.terminate()
        codes = [p.wait(15) for p in running]
        for side in "" if WINDOWS else "ab":
            subprocess.run(["ip", "netns", "del", f"multidrop-{side}"], check=False)
        for name, log in logs.items():
            lines = log.read_text("utf-8", "replace").splitlines()
            print(f"--- {name}", *lines[-(8 if ok else 40):], sep="\n")
    # Windows knows no polite way to end a program without a window.
    clean = (WINDOWS or codes[:4] == [0] * 4) and not any("Sanitizer" in log.read_text(errors="replace") for log in logs.values())
    shutil.rmtree(folder)
    print("transfer:", "ok" if ok else "FAILED", "| clean end:", "ok" if clean else f"FAILED {codes}")
    return 0 if ok and clean else 1


if __name__ == "__main__":
    if sys.argv[1] == "--receive":
        asyncio.run(receive(Path(sys.argv[2])))
    elif sys.argv[1] == "--send":
        asyncio.run(send(Path(sys.argv[2]), [Path(p) for p in sys.argv[3:]]))
    elif not WINDOWS and os.geteuid():
        sys.exit("needs root, for the network namespaces")
    else:
        sys.exit(main(sys.argv[1], sys.argv[2]))
