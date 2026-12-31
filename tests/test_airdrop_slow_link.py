"""AirDrop sender over a bad radio link: progress is what has arrived, a dead
connection ends with an error, a slow one is left alone."""

import asyncio
import os
import socket
import ssl
import sys

import pytest

from multidrop.backends.airdrop import client, link
from multidrop.backends.localsend.identity import Identity
from multidrop.core import TransferError

SIZE = 12_000_000
linux = pytest.mark.skipif(sys.platform != "linux", reason="TCP_INFO and the options are Linux")


class Events(list):
    def __call__(self, event, details):
        self.append((event, details))

    def of(self, name):
        return [d for e, d in self if e == name]


@pytest.fixture
async def receiver(tmp_path):
    """A receiver that accepts, then reads the upload as `read(reader)` says
    and answers 200 if that returns."""
    servers, tasks = [], set()

    async def make(read):
        context = Identity.load_or_create(tmp_path / "id", common_name="t").server_ssl_context()

        async def serve(reader, writer):
            tasks.add(asyncio.current_task())
            try:
                await reader.readuntil(b"\r\n\r\n")             # /Ask
                if b"chunked" not in (rest := await reader.read(1 << 16)):
                    assert rest.startswith(b"bplist")
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
                await reader.readuntil(b"\r\n\r\n")             # /Upload
                await read(reader)
                writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 0\r\n\r\n")
                await writer.drain()
            finally:
                writer.transport.abort()

        sock = socket.socket()
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 1 << 16)
        sock.bind(("127.0.0.1", 0))
        server = await asyncio.start_server(serve, sock=sock, ssl=context, limit=1 << 16)
        servers.append(server)
        return sock.getsockname()[1]

    yield make
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    for server in servers:
        server.close()


async def send(port, tmp_path, events):
    f = tmp_path / "video.mov"
    f.write_bytes(os.urandom(SIZE))         # does not get smaller
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    async with client.session(context, limit=1) as http:
        await client.send(http, "127.0.0.1", port, our_name="PC", sender_id="1", model="PC",
                          paths=[f], urls=[], on_event=events, target="iPhone")


async def drain(reader, rate=0):
    """Read the body to its end, at `rate` bytes a second if given."""
    tail = b""
    while not tail.endswith(b"\r\n0\r\n\r\n"):
        chunk = await reader.read(1 << 16)
        if not chunk:
            raise EOFError("the sender hung up")
        tail = (tail + chunk)[-7:]
        if rate:
            await asyncio.sleep(len(chunk) / rate)


@linux
async def test_progress_is_what_has_arrived(receiver, tmp_path, monkeypatch):
    """The buffers here swallow megabytes that the receiver has not seen."""
    monkeypatch.setattr(client, "LOOK", 0.05)
    events, go_on, seen = Events(), asyncio.Event(), 0

    async def read(reader):
        nonlocal seen
        while seen < 1_000_000:
            seen += len(await reader.read(1 << 16))
        await go_on.wait()
        await drain(reader)

    sending = asyncio.ensure_future(send(await receiver(read), tmp_path, events))
    await asyncio.sleep(1)
    stuck_at = events.of("progress")[-1]["done"]
    go_on.set()
    await asyncio.wait_for(sending, 20)
    done = [d["done"] for d in events.of("progress")]
    # confirmed by the receiver's system, whose buffers hold a little more
    assert seen <= stuck_at < seen + 1_500_000
    assert done == sorted(done) and done[-1] == SIZE and events.of("done")


@linux
async def test_receiver_that_stops_reading(receiver, tmp_path, monkeypatch):
    monkeypatch.setattr(client, "LOOK", 0.05)
    monkeypatch.setattr(client, "STALLED", 0.6)
    events = Events()

    async def read(reader):
        await reader.read(1000)
        await asyncio.sleep(60)

    port = await receiver(read)
    with pytest.raises(TransferError, match="iPhone broke off: nothing has arrived"):
        await asyncio.wait_for(send(port, tmp_path, events), 10)
    assert not events.of("file_sent") and not events.of("done")


@linux
async def test_slow_is_not_dead(receiver, tmp_path, monkeypatch):
    """It takes much longer than STALLED, but something keeps arriving."""
    monkeypatch.setattr(client, "LOOK", 0.05)
    monkeypatch.setattr(client, "STALLED", 0.6)
    events, loop = Events(), asyncio.get_running_loop()

    begun = loop.time()
    port = await receiver(lambda reader: drain(reader, 5_000_000))
    await asyncio.wait_for(send(port, tmp_path, events), 30)
    assert loop.time() - begun > 3 * client.STALLED and events.of("done")


async def test_pause_without_tcp_info(receiver, tmp_path, monkeypatch):
    """Windows does not tell what arrives, so silence there proves nothing."""
    monkeypatch.setattr(link, "LINUX", False)
    monkeypatch.setattr(client, "LOOK", 0.05)
    monkeypatch.setattr(client, "STALLED", 0.6)
    events = Events()

    async def read(reader):
        await reader.read(1000)
        await asyncio.sleep(3 * client.STALLED)
        await drain(reader)

    await asyncio.wait_for(send(await receiver(read), tmp_path, events), 30)
    done = [d["done"] for d in events.of("progress")]
    assert done == sorted(done) and done[-1] == SIZE and events.of("done")


@linux
async def test_connection_keeps_trying(receiver, tmp_path):
    """Every second, and still for two minutes: with the shorter pauses alone
    Linux would give up after 15 seconds."""
    context = ssl.create_default_context()
    context.check_hostname, context.verify_mode = False, ssl.CERT_NONE
    port = await receiver(drain)
    async with client.session(context) as http:
        async with http.post(f"https://127.0.0.1:{port}/Ask", data=b"bplist"):
            sock = http.connector.transport.get_extra_info("socket")

            def option(number):
                return sock.getsockopt(socket.IPPROTO_TCP, number)

            assert option(socket.TCP_USER_TIMEOUT) == 120_000
            assert option(link.TCP_THIN_LINEAR_TIMEOUTS) == 1
            try:
                assert option(link.TCP_RTO_MAX_MS) == 1000
            except OSError:         # before Linux 6.15
                pass
