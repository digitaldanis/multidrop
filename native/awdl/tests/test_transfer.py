#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-or-later
"""AirDrop transfers through our own radio stack, without a Wi-Fi card.

    sudo python3 test_transfer.py <multidrop-radio> <multidrop-awdl>
    python test_transfer.py <multidrop-radio.exe> <multidrop-awdl.exe> <other computer>

Two computers that share nothing but "the air":

    MultiDrop A - awdl0 - multidrop-awdl - multidrop-radio
                                                  |  UDP
    MultiDrop B - awdl0 - multidrop-awdl - multidrop-radio

On Linux each is a network namespace. On Windows (as administrator) A is
Windows and B a Linux in WSL 2: Windows never puts packets between two of its
own adapters on the wire. <other computer> is a folder with B's programs,
`multidrop-radio`, `multidrop-awdl` and `python/` (MultiDrop and what it needs).

The radios have no hardware, everything above them is what runs in real use:
one finds the other by mDNS over AWDL, asks, and sends files, which must arrive
intact. First A sends to B, then B to A.
"""

import asyncio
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
WSL = ("wsl.exe", "-d", os.environ.get("MULTIDROP_WSL", "Ubuntu-24.04"), "-u", "root", "--exec")
FILES = {"photo.jpg": 3_000_000, "Grüße.txt": 30, "empty": 0}
LEAST_FRAMES = 1500             # that many it takes at least for the photo


def content(name: str) -> bytes:
    return random.Random(name).randbytes(FILES[name])


def backend(name: str, folder: Path):
    from multidrop.backends.airdrop import AirDropBackend
    from multidrop.config import Config
    cfg = Config(alias=name, state_dir=folder / "state", download_dir=folder / "inbox")
    cfg.download_dir.mkdir(parents=True)
    cfg.airdrop.ble = False
    return AirDropBackend(cfg)


async def receive(folder: Path) -> int:
    done = asyncio.Event()

    async def accept(offer):
        return {f.id for f in offer.files}

    def event(name, details):
        if name == "session_done":
            done.set()

    server = backend("Receiver", folder)
    await server.start(accept, event)
    print("receiver is up on", server.server.host, server.port, flush=True)
    await asyncio.wait_for(done.wait(), 120)
    await asyncio.sleep(1)
    got = {p.name: p.read_bytes() for p in (folder / "inbox").iterdir()}
    intact = got == {name: content(name) for name in FILES}
    print("received", {name: len(data) for name, data in got.items()},
          "intact" if intact else "DAMAGED", flush=True)
    return 0 if intact else 1


async def send(folder: Path) -> int:
    client = backend("Sender", folder)
    files = [folder / name for name in FILES]
    for path in files:
        path.write_bytes(content(path.name))
    try:
        for attempt in range(5):
            begun = time.monotonic()
            found = await client.discover(4)
            print(f"search {attempt + 1}: {[d.name for d in found]} "
                  f"after {time.monotonic() - begun:.1f} s", flush=True)
            if time.monotonic() - begun > 9:
                raise SystemExit("found somebody but could not reach them")
            if found:
                break
        device = next(d for d in found if d.name == "Receiver")
        begun = time.monotonic()
        await client.send(device, files)
        seconds = time.monotonic() - begun
        print(f"{sum(FILES.values())} bytes in {seconds:.1f} s = "
              f"{sum(FILES.values()) * 8 / seconds / 1e6:.1f} Mb/s", flush=True)
    finally:
        await client.stop()
    return 0


class Computer:
    """One of the two: how to run something on it, and what its radio hears."""

    def __init__(self, side: str, logs: Path, programs: tuple[str, str], air: str):
        self.side, self.logs, self.air = side, logs, air
        self.radio, self.awdl = programs
        self.python = (sys.executable, "-u", __file__)
        self.source = str(SRC)
        self.folder = str(logs / side)
        self.pipe = rf"\\.\pipe\multidrop-air-{side}" if WINDOWS else f"{self.folder}.sock"

    def inside(self, *args: str) -> tuple[str, ...]:
        return args

    def spawn(self, name: str, *args: str) -> subprocess.Popen:
        with self.log(name).open("w") as out:
            return subprocess.Popen(
                args, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                env={**os.environ, "PYTHONPATH": self.source, "PYTHONUTF8": "1"})

    def log(self, name: str) -> Path:
        return self.logs / f"{name}-{self.side}.log"

    def start(self) -> list[subprocess.Popen]:
        return [self.spawn("radio", *self.on_air(self.radio, "serve", "--card", "loopback",
                                                 "--channel", "44", "--air", self.air, "--name", self.pipe,
                                                 "--max-seconds", "300")),
                self.spawn("awdl", *self.inside(self.awdl, "-c", "44", "-S", "intersect",
                                                "-p", self.pipe))]

    def on_air(self, *args: str) -> tuple[str, ...]:
        return args             # the radio itself is outside the namespace

    def multidrop(self, what: str) -> subprocess.Popen:
        return self.spawn(what, *self.inside(*self.python, f"--{what}", f"{self.folder}/{what}"))

    def data_frames(self) -> int:
        """Received so far, from the line the AWDL program writes every 2 s."""
        found = re.findall(r"rx action \d+, data (\d+)", self.log("awdl").read_text("utf-8", "replace"))
        return int(found[-1]) if found else 0

    def end(self) -> None:
        pass


class Namespace(Computer):
    def __init__(self, *args):
        super().__init__(*args)
        self.name = f"multidrop-{self.side}"
        subprocess.run(["ip", "netns", "add", self.name], check=True)
        subprocess.run(self.inside("ip", "link", "set", "lo", "up"), check=True)

    def inside(self, *args):
        return "ip", "netns", "exec", self.name, *args

    def end(self):
        subprocess.run(["ip", "netns", "del", self.name], check=False)


class Wsl(Computer):
    def __init__(self, side: str, logs: Path, programs: Path, air: str):
        there = wsl("wslpath", "-a", programs.resolve().as_posix())
        wsl("sh", "-c", 'rm -rf /tmp/peer && cp -r "$0" /tmp/peer && chmod +x /tmp/peer/multidrop-*', there)
        super().__init__(side, logs, ("/tmp/peer/multidrop-radio", "/tmp/peer/multidrop-awdl"), air)
        self.folder, self.pipe = "/tmp/peer/files", "/tmp/peer/air.sock"
        test = wsl("wslpath", "-a", Path(__file__).resolve().as_posix())
        self.python = ("env", "PYTHONPATH=/tmp/peer/python", "python3", "-u", test)

    def inside(self, *args):
        return *WSL, *args

    on_air = inside

    def end(self):
        subprocess.run(["wsl.exe", "--terminate", WSL[2]], check=False, stdout=subprocess.DEVNULL)


def wsl(*args: str) -> str:
    return subprocess.run([*WSL, *args], check=True, capture_output=True, text=True,
                          encoding="utf-8").stdout.strip()


def computers(logs: Path, radio: str, awdl: str, other: str | None) -> list[Computer]:
    if not WINDOWS:
        return [Namespace("a", logs, (radio, awdl), "47101:47102"),
                Namespace("b", logs, (radio, awdl), "47102:47101")]
    linux = wsl("hostname", "-I").split()[0]
    windows = wsl("ip", "route", "show", "default").split()[2]
    print(f"Windows is {windows}, Linux is {linux}")
    return [Computer("a", logs, (radio, awdl), f"47101:47102@{linux}"),
            Wsl("b", logs, Path(other), f"47102:47101@{windows}")]


def transfer(sender: Computer, receiver: Computer) -> bool:
    before = receiver.data_frames()
    server = receiver.multidrop("receive")
    try:
        time.sleep(4)
        codes = [sender.multidrop("send").wait(120), server.wait(120)]
    finally:
        server.terminate()
    time.sleep(3)
    crossed = receiver.data_frames() - before
    print(f"{sender.side} to {receiver.side}: exit codes {codes}, {crossed} data frames over the air")
    return codes == [0, 0] and crossed > LEAST_FRAMES       # not some shortcut inside the system


def main(radio: str, awdl: str, other: str | None = None) -> int:
    logs = Path(tempfile.mkdtemp(prefix="multidrop-air-"))
    both: list[Computer] = []
    running: list[subprocess.Popen] = []
    ok, codes = False, []
    try:
        both = computers(logs, radio, awdl, other)
        for computer in both:
            running += computer.start()
        time.sleep(3)
        ok = transfer(*both) and transfer(*reversed(both))
    finally:
        for p in reversed(running):
            p.terminate()
        codes = [p.wait(15) for p in running]
        for computer in both:
            computer.end()
        texts = {log.stem: log.read_text("utf-8", "replace") for log in sorted(logs.glob("*.log"))}
        for name, text in texts.items():
            print(f"--- {name}", *text.splitlines()[-(8 if ok else 40):], sep="\n")
    # Windows knows no polite way to end a program without a window.
    clean = (WINDOWS or codes == [0] * 4) and not any("Sanitizer" in text for text in texts.values())
    shutil.rmtree(logs)
    print("transfer:", "ok" if ok else "FAILED", "| clean end:", "ok" if clean else f"FAILED {codes}")
    return 0 if ok and clean else 1


if __name__ == "__main__":
    if sys.argv[1] in ("--receive", "--send"):
        sys.exit(asyncio.run((receive if sys.argv[1] == "--receive" else send)(Path(sys.argv[2]))))
    if not WINDOWS and os.geteuid():
        sys.exit("needs root, for the network namespaces")
    sys.exit(main(*sys.argv[1:]))
