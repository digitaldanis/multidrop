"""multidropd as the app sees it: its API, and keeping it running."""

from __future__ import annotations

import http.client
import json
import os
import shutil
import signal
import socket
import struct
import subprocess
import time
from collections.abc import Iterator
from pathlib import Path

from .common import runtime_dir, state_dir


def daemon_pid(sock: Path) -> int | None:
    """PID of the process serving the API socket, None if nobody answers."""
    try:
        with socket.socket(socket.AF_UNIX) as s:
            s.connect(str(sock))
            cred = s.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,
                                struct.calcsize("3i"))
    except OSError:
        return None
    pid, uid, _ = struct.unpack("3i", cred)
    return pid if uid == os.getuid() else None


class ApiError(Exception):
    pass


class _UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path: Path, timeout: float):
        super().__init__("localhost", timeout=timeout)
        self._path = path

    def connect(self) -> None:
        s = socket.socket(socket.AF_UNIX)
        s.settimeout(self.timeout)
        s.connect(str(self._path))
        self.sock = s


class Api:
    """Blocking client; the UI calls it from worker threads."""

    def __init__(self, sock: Path):
        self.sock = sock

    def request(self, method: str, path: str, body: dict | None = None,
                timeout: float = 30):
        conn = _UnixHTTP(self.sock, timeout)
        try:
            data = json.dumps(body).encode() if body is not None else None
            headers = {"Content-Type": "application/json"} if data else {}
            conn.request(method, path, body=data, headers=headers)
            r = conn.getresponse()
            raw = r.read()
        except OSError as e:
            raise ApiError(f"multidropd not reachable ({e})") from e
        finally:
            conn.close()
        try:
            out = json.loads(raw) if raw else None
        except ValueError:
            out = None
        if r.status >= 400:
            msg = out.get("error") if isinstance(out, dict) else None
            raise ApiError(msg or f"HTTP {r.status}")
        return out

    def events(self, since: int = 0) -> Iterator[dict]:
        """Server-sent events until the daemon closes the stream."""
        conn = _UnixHTTP(self.sock, timeout=45)      # the daemon pings every 15 s
        try:
            conn.request("GET", f"/api/events?since={since}")
            r = conn.getresponse()
            if r.status != 200:
                raise ApiError(f"HTTP {r.status}")
            while line := r.readline():
                if line.startswith(b"data: "):
                    try:
                        yield json.loads(line[6:])
                    except ValueError:
                        pass
        finally:
            conn.close()


class Services:
    """Keeps multidropd running."""

    def __init__(self, venv: Path):
        self.venv = venv
        self.sock = runtime_dir() / "multidropd.sock"
        self.logs = state_dir()
        self.daemon: subprocess.Popen | None = None
        self.daemon_started = 0.0

    def spawn(self, argv: list[str], log_name: str) -> subprocess.Popen:
        self.logs.mkdir(parents=True, exist_ok=True)
        with open(self.logs / log_name, "ab") as log:
            # Own session: survives the app, gets no terminal signals.
            return subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=log,
                                    stderr=subprocess.STDOUT, start_new_session=True)

    def command(self, name: str) -> str:
        """The venv's program in a checkout, else the installed one (.deb: /usr/bin)."""
        local = self.venv / "bin" / name
        if local.exists():
            return str(local)
        return shutil.which(name) or str(local)

    def pid(self) -> int | None:
        return daemon_pid(self.sock)

    def orphans(self) -> list[int]:
        """multidropd processes meant for our socket that do not own it (two
        started at once both pass the daemon's socket check; the loser lingers
        and advertises this PC as a peer)."""
        owner, out = self.pid(), []
        for proc in Path("/proc").iterdir():
            if not proc.name.isdigit() or int(proc.name) == owner:
                continue
            try:
                if proc.stat().st_uid != os.getuid():
                    continue
                argv = (proc / "cmdline").read_bytes().split(b"\0")
                # Only default instances (a --config one has its own socket) …
                if not any(a.endswith(b"bin/multidropd") for a in argv[:2]) \
                        or b"--config" in argv:
                    continue
                # … with our runtime directory: any other one is somebody else's.
                env = dict(e.partition(b"=")[::2]
                           for e in (proc / "environ").read_bytes().split(b"\0"))
            except OSError:
                continue
            if env.get(b"XDG_RUNTIME_DIR", b"") == os.environb.get(b"XDG_RUNTIME_DIR", b""):
                out.append(int(proc.name))
        return out

    def ensure_daemon(self) -> None:
        if self.pid() is not None:
            for pid in self.orphans():
                try:
                    os.kill(pid, signal.SIGTERM)
                except OSError:
                    pass
            return
        if self.daemon is not None and self.daemon.poll() is None \
                and time.time() - self.daemon_started > 20:
            # Running but without a socket (lost it to another instance): restart.
            self.daemon.terminate()
            try:
                self.daemon.wait(5)
            except subprocess.TimeoutExpired:
                self.daemon.kill()
        if self.daemon is None or self.daemon.poll() is not None:
            self.daemon = self.spawn([self.command("multidropd")], "desktop-daemon.log")
            self.daemon_started = time.time()
