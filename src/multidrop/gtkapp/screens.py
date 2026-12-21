"""AirPlay screen mirroring with doubletake."""

from __future__ import annotations

import json
import os
import shutil
import socket
import subprocess
import time
from pathlib import Path

from .service import ApiError


def log_tail(path: Path, lines: int = 8) -> str:
    try:
        return "\n".join(path.read_text(errors="replace").splitlines()[-lines:])
    except OSError:
        return ""


def doubletake_bin(name: str) -> str | None:
    """tools/fetch-doubletake.sh installs to ~/.local/lib, packages to $PATH."""
    local = Path.home() / ".local/lib/multidrop/doubletake" / name
    if os.access(local, os.X_OK):
        return str(local)
    return shutil.which(name)


def is_mirror_target(device: dict, caps: dict[str, dict]) -> bool:
    """caps: multidropd's /api/airplay entries by device id and IP. Receivers
    that announce no screen mirroring (speakers) are hidden; unknown ones are
    shown, so nothing disappears just because its mDNS answer was late."""
    info = caps.get((device.get("device_id") or "").upper()) or caps.get(device.get("ip") or "")
    return info is None or info.get("screen") is not False


class Mirror:
    """doubletake's daemon: discovery, pairing PIN, streams. JSON request and
    response over $XDG_RUNTIME_DIR/doubletake.sock (doubletake-ctl's protocol)."""

    def __init__(self, sock: Path | None = None):
        rt = os.environ.get("XDG_RUNTIME_DIR") or "/tmp"
        self.sock = sock or Path(rt) / "doubletake.sock"
        self.proc: subprocess.Popen | None = None

    def request(self, cmd: str, timeout: float = 30, **fields) -> dict:
        req = {"cmd": cmd, **{k: v for k, v in fields.items() if v}}
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.settimeout(timeout)
                s.connect(str(self.sock))
                s.sendall(json.dumps(req).encode() + b"\n")
                buf = b""
                while True:
                    chunk = s.recv(65536)
                    if not chunk:
                        break
                    buf += chunk
                    try:
                        return json.loads(buf)
                    except ValueError:
                        continue        # incomplete
        except OSError as e:
            raise ApiError(f"doubletake not reachable ({e})") from e
        raise ApiError("doubletake: empty answer")

    def alive(self) -> bool:
        try:
            return bool(self.request("status", timeout=3).get("ok"))
        except ApiError:
            return False

    def ensure(self, log_dir: Path) -> None:
        if self.alive():
            return
        binary = doubletake_bin("doubletake")
        if binary is None:
            raise ApiError("doubletake is missing (run multidrop-fetch-doubletake "
                           "or tools/fetch-doubletake.sh)")
            argv = [binary, "-daemonize", "-socket", str(self.sock)]
        if not shutil.which("pactl"):
            argv.append("-no-audio")        # its audio capture needs pactl
        log_dir.mkdir(parents=True, exist_ok=True)
        with open(log_dir / "doubletake.log", "ab") as log:
            self.proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log,
                                         stderr=subprocess.STDOUT, start_new_session=True)
        for _ in range(50):
            if self.alive():
                return
            if self.proc.poll() is not None:
                raise ApiError(f"doubletake exited: {log_tail(log_dir / 'doubletake.log', 2)}")
            time.sleep(0.1)
        raise ApiError("doubletake does not start")

    def stop(self) -> None:
        """Ends streams; stops the daemon only if we started it."""
        try:
            self.request("disconnect", timeout=5)
        except ApiError:
            pass
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
