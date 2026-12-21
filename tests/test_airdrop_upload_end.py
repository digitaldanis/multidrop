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
