"""AirDrop receiver, on loopback: an upload whose body never gets its last
chunk (iPhones after a video or Live Photo, winawdl DESIGN-NOTES)."""

import asyncio
import plistlib
import ssl
import tempfile
import zlib

import aiohttp
import pytest

from multidrop.backends.airdrop import archive
from multidrop.backends.airdrop import server as srv
from multidrop.backends.airdrop.server import AirDropServer

REG = 0o100644


def odc(entries):
    out = b""
    for name, mode, data in entries + [("TRAILER!!!", 0, b"")]:
        out += archive._odc_header(name, mode, len(data), 1, 0) + data
    return out


def dvzip(payload, block=1000):
    """Alternate stored and zlib-compressed blocks, as iOS might."""
    out = b""
    for i in range(0, len(payload), block):
        part = payload[i:i + block]
        if (i // block) % 2:
            out += (0x80000000 | len(part)).to_bytes(4, "big") + part
        else:
            z = zlib.compress(part)
            out += len(z).to_bytes(4, "big") + z
    return out


class Events(list):
    def __call__(self, event, details):
        self.append((event, details))

    def of(self, name):
        return [d for e, d in self if e == name]


async def upload_without_end(port: int, body: bytes) -> int:
    """POST /Upload chunked, as an iPhone does after a video: every chunk of
    the body, then nothing - no zero-length chunk. Returns the HTTP status."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
    try:
        writer.write(b"POST /Upload HTTP/1.1\r\nHost: pc\r\n"
                     b"Content-Type: application/x-dvzip\r\nTransfer-Encoding: chunked\r\n\r\n"
                     + f"{len(body):x}\r\n".encode() + body + b"\r\n")
        await writer.drain()
        status = await asyncio.wait_for(reader.readline(), 10)
        return int(status.split()[1])
    finally:
        writer.close()


@pytest.fixture
async def receiver(tmp_path, monkeypatch):
    from multidrop.backends.localsend.identity import Identity
    monkeypatch.setattr(srv, "END_WAIT", 0.2)
    monkeypatch.setattr(srv, "READ_IDLE", 0.8)
    events = Events()

    async def on_offer(offer):
        return {f.id for f in offer.files}
    ident = Identity.load_or_create(tmp_path / "id", common_name="t")
    server = AirDropServer(name="PC", model="MacBookPro18,3", download_dir=tmp_path / "in",
                           host="127.0.0.1", port=0, ssl_context=ident.server_ssl_context(),
                           on_offer=on_offer, on_event=events)
    await server.start()
    http = aiohttp.ClientSession()

    async def ask() -> int:
        body = plistlib.dumps({"SenderComputerName": "iPhone", "Files": [
            {"FileName": "IMG_0001.MOV", "FileType": "public.movie"}]}, fmt=plistlib.FMT_BINARY)
        async with http.post(f"https://127.0.0.1:{server.port}/Ask", data=body, ssl=False) as r:
            return r.status

    yield server, ask, tmp_path / "in", events
    await http.close()
    await server.stop()


async def test_upload_without_end_chunk_is_taken_once_whole(receiver):
    server, ask, inbox, events = receiver
    video = bytes(range(256)) * 400
    assert await ask() == 200
    assert await upload_without_end(server.port,
                                    dvzip(odc([("./IMG_0001.MOV", REG, video)]))) == 200
    assert (inbox / "IMG_0001.MOV").read_bytes() == video
    assert events.of("session_done")


async def test_upload_stalled_before_the_end_fails(receiver):
    server, ask, inbox, events = receiver
    whole = dvzip(odc([("./IMG_0002.MOV", REG, bytes(range(256)) * 400)]))
    assert await ask() == 200
    assert await upload_without_end(server.port, whole[:len(whole) // 2]) == 408
    assert "stalled" in events.of("failed")[-1]["error"]
    assert not (inbox / "IMG_0002.MOV").exists()


def test_archive_is_complete(tmp_path):
    whole = dvzip(odc([("./a.bin", REG, b"A" * 5000)]))
    for body, expected in ((whole, True), (whole[:-40], False), (b"", False)):
        with tempfile.TemporaryFile(dir=tmp_path) as f:
            f.write(body)
            assert archive.is_complete(f, 1 << 30) is expected
            assert f.tell() == len(body)        # left at the end, for more data


async def raw_upload(port: int, head: bytes, parts: list[bytes], gap: float) -> int | None:
    """Send `parts` with `gap` seconds between them; the HTTP status, or None
    if the connection was closed without one."""
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    reader, writer = await asyncio.open_connection("127.0.0.1", port, ssl=ctx)
    try:
        writer.write(head)
        for i, part in enumerate(parts):
            if i:
                await asyncio.sleep(gap)
            writer.write(part)
            await writer.drain()
        line = await asyncio.wait_for(reader.readline(), 10)
        return int(line.split()[1]) if line else None
    finally:
        writer.close()


def chunked(data: bytes) -> bytes:
    return f"{len(data):x}\r\n".encode() + data + b"\r\n"


async def test_pause_in_the_middle_then_the_rest(receiver):
    """A pause longer than END_WAIT in the middle is not the end: the check
    finds half an archive and keeps reading."""
    server, ask, inbox, events = receiver
    video = bytes(range(256)) * 400
    whole = dvzip(odc([("./IMG_0003.MOV", REG, video)]))
    half = len(whole) // 2
    assert await ask() == 200
    head = (b"POST /Upload HTTP/1.1\r\nHost: pc\r\nContent-Type: application/x-dvzip\r\n"
            b"Transfer-Encoding: chunked\r\n\r\n")
    status = await raw_upload(server.port, head,
                              [chunked(whole[:half]), chunked(whole[half:]) + b"0\r\n\r\n"],
                              gap=srv.END_WAIT * 2)
    assert status == 200
    assert (inbox / "IMG_0003.MOV").read_bytes() == video


async def test_content_length_body_that_stops_short_fails(receiver):
    server, ask, inbox, events = receiver
    whole = dvzip(odc([("./IMG_0004.MOV", REG, bytes(range(256)) * 400)]))
    assert await ask() == 200
    head = (b"POST /Upload HTTP/1.1\r\nHost: pc\r\nContent-Type: application/x-dvzip\r\n"
            + f"Content-Length: {len(whole)}\r\n\r\n".encode())
    assert await raw_upload(server.port, head, [whole[: len(whole) // 2]], gap=0) == 408
    assert not (inbox / "IMG_0004.MOV").exists()


async def test_sender_hangs_up_mid_upload(receiver):
    server, ask, inbox, events = receiver
    whole = dvzip(odc([("./IMG_0005.MOV", REG, bytes(range(256)) * 400)]))
    assert await ask() == 200
    ctx = ssl.create_default_context()
    ctx.check_hostname, ctx.verify_mode = False, ssl.CERT_NONE
    _, writer = await asyncio.open_connection("127.0.0.1", server.port, ssl=ctx)
    writer.write(b"POST /Upload HTTP/1.1\r\nHost: pc\r\nContent-Type: application/x-dvzip\r\n"
                 b"Transfer-Encoding: chunked\r\n\r\n" + chunked(whole[: len(whole) // 2]))
    await writer.drain()
    writer.close()
    for _ in range(50):                 # the receiver notices and cleans up
        if events.of("failed") or events.of("session_done"):
            break
        await asyncio.sleep(0.05)
    await asyncio.sleep(srv.READ_IDLE + 0.3)
    assert not (inbox / "IMG_0005.MOV").exists()
    assert not list(inbox.glob("*.part")) and not list(inbox.glob("tmp*"))
