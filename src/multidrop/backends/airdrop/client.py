"""AirDrop sender: /Discover, /Ask (wait for the receiver to accept), /Upload.

The backend uses a short-lived connection for Discover, and passes a fresh
session to send() for Ask/Upload. Apple's Discover connection cannot be reused.

As opendrop's client: binary plists, the upload is a gzip-compressed odc cpio
with "./name" paths (Content-Type application/x-cpio), sent chunked. URLs go
in the Ask's "Items" and need no upload.

The Ask has the fields today's senders use (observed from macOS/iOS 26 by
omdrop, see docs/RESEARCH.md): TransferID, TransferType (files/links), Items,
per file FileSize, FileIcon (JPEG preview, only if Pillow is installed). The
upload carries TotalBytes and TransferID headers like a Mac's.
"""

from __future__ import annotations

import asyncio
import io
import logging
import mimetypes
import plistlib
import ssl
import time
import unicodedata
import uuid
from pathlib import Path

import aiohttp
import yarl

from multidrop.core import EventHandler, TransferError

from . import archive, link, plist

log = logging.getLogger(__name__)

ASK_TIMEOUT = 300          # the receiver's user has this long to accept
# An upload fails when nothing arrives for this long, or no answer comes after it.
STALLED = 120.0
LOOK = 0.5                 # seconds between looks at what has arrived
# Sent in the TLS handshake. Without it the peer's address goes out as the name,
# "fe80::…%awdl0": Apple does not mind, Owly's receiver hangs up.
SERVER_NAME = "airdrop.local"
# Any device in radio range may answer /Discover: limits for what it sends.
MAX_ANSWER = 1024 * 1024
MAX_NAME = 100
DIRECTION = set("\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
UTI = {"image/jpeg": "public.jpeg", "image/png": "public.png", "image/heic": "public.heic",
       "video/mp4": "public.mpeg-4", "video/quicktime": "com.apple.quicktime-movie",
       "application/pdf": "com.adobe.pdf", "text/plain": "public.plain-text",
       "application/zip": "public.zip-archive"}


def uti_for(path: Path) -> str:
    if path.is_dir():
        return "public.folder"
    mime = mimetypes.guess_type(path.name)[0] or ""
    return UTI.get(mime, "public.data")


def size_of(path: Path) -> int:
    if path.is_dir():
        return sum(p.stat().st_size for p in path.rglob("*") if p.is_file())
    return path.stat().st_size


def file_icon(paths: list[Path]) -> bytes | None:
    """JPEG preview of the first image, as senders put into the Ask."""
    try:
        from PIL import Image
    except ImportError:
        return None
    for p in paths:
        if p.is_file() and (mimetypes.guess_type(p.name)[0] or "").startswith("image/"):
            try:
                with Image.open(p) as im:
                    im.thumbnail((240, 240))
                    buf = io.BytesIO()
                    im.convert("RGB").save(buf, "JPEG", quality=80)
                    return buf.getvalue()
            except Exception:
                return None
    return None


def build_ask(our_name: str, sender_id: str, model: str, paths: list[Path],
              urls: list[str], transfer_id: str) -> dict:
    ask = {"TransferID": {"id": transfer_id}, "SenderComputerName": our_name,
           "SenderModelName": model, "SenderID": sender_id, "ConvertMediaFormats": False}
    if paths:
        ask.update(TransferType={"files": {}}, BundleID="com.apple.finder", Items=[])
        ask["Files"] = [{"FileName": p.name, "FileType": uti_for(p), "FileSize": size_of(p),
                         "FileBomPath": f"./{p.name}", "FileIsDirectory": p.is_dir(),
                         "ConvertMediaFormats": False} for p in paths]
        icon = file_icon(paths)
        if icon:
            ask["FileIcon"] = icon
    else:
        ask.update(TransferType={"links": {}}, BundleID="com.apple.Safari", Items=list(urls))
    return ask


def url_for(host: str, port: int, path: str) -> yarl.URL:
    return yarl.URL.build(scheme="https", host=host, port=port, path=path)


class Connector(aiohttp.TCPConnector):
    """Connections made for the radio link, see link.py."""
    transport: asyncio.BaseTransport | None = None      # of the last connection handed out

    async def connect(self, *args, **kwargs):
        connection = await super().connect(*args, **kwargs)
        self.transport = connection.transport
        link.keep_trying(self.transport)
        return connection


def session(context: ssl.SSLContext, **connector) -> aiohttp.ClientSession:
    """For requests to AirDrop receivers. They do not compress their answers, so
    nothing is unpacked: a small answer could become a huge one."""
    return aiohttp.ClientSession(
        connector=Connector(ssl=context, **connector), auto_decompress=False,
        headers={"Accept-Encoding": "identity", "User-Agent": "AirDrop/1.0"})


def shown(value) -> str | None:
    """A name from a stranger, fit for a list and a terminal; None if it is none."""
    if not isinstance(value, str):
        return None
    name = " ".join(value[:4 * MAX_NAME].split())
    return "".join(c for c in name if unicodedata.category(c) not in ("Cc", "Cs")
                   and c not in DIRECTION)[:MAX_NAME].strip() or None


async def _post(http: aiohttp.ClientSession, host: str, port: int, path: str, body: dict,
                timeout: aiohttp.ClientTimeout) -> tuple[int, dict]:
    data = plistlib.dumps(body, fmt=plistlib.FMT_BINARY)
    async with http.post(url_for(host, port, path), data=data,
                         headers={"Content-Type": "application/octet-stream"},
                         server_hostname=SERVER_NAME, allow_redirects=False,
                         timeout=timeout) as r:
        raw = bytearray()
        async for chunk in r.content.iter_chunked(1 << 16):
            raw += chunk
            if len(raw) > MAX_ANSWER:
                raise TransferError(f"{path}: the answer is too long")
    try:
        answer = plist.loads(raw) if raw else {}
    except Exception:
        answer = {}
    return r.status, answer


async def discover(http: aiohttp.ClientSession, host: str, port: int,
                   connect: float | None = None) -> dict:
    """What the receiver says about itself; its name and model are safe to show.
    `connect`: give up on a peer that has not finished the handshake by then."""
    status, answer = await _post(http, host, port, "/Discover",
                                 {"DeviceSupportFlags": 111611},
                                 aiohttp.ClientTimeout(total=10, sock_connect=connect))
    if status != 200:
        raise TransferError(f"/Discover: HTTP {status}")
    return answer | {key: shown(answer.get(key))
                     for key in ("ReceiverComputerName", "ReceiverModelName")}


async def send(http: aiohttp.ClientSession, host: str, port: int, *, our_name: str,
               sender_id: str, model: str, paths: list[Path], urls: list[str],
               on_event: EventHandler, target: str) -> None:
    try:
        await _send(http, host, port, our_name, sender_id, model, paths, urls, on_event, target)
    except TimeoutError:
        raise TransferError(f"{target} did not answer in time") from None
    except (aiohttp.ClientError, OSError) as e:
        raise TransferError(f"connection to {target} failed: {e}") from None


async def _send(http, host, port, our_name, sender_id, model, paths, urls, on_event, target):
    # The backend has completed Discover on its separate, short-lived socket.
    transfer_id = str(uuid.uuid4()).upper()
    ask = build_ask(our_name, sender_id, model, paths, urls, transfer_id)
    on_event("waiting", {"to": target})
    status, _ = await _post(http, host, port, "/Ask", ask,
                            aiohttp.ClientTimeout(total=ASK_TIMEOUT))
    if status != 200:
        on_event("rejected", {"to": target, "status": status})
        raise TransferError(f"rejected by receiver (HTTP {status})")
    if not paths:
        on_event("done", {"to": target, "files": len(urls)})
        return

    entries = archive.bom_entries(paths)
    total = sum(p.stat().st_size for p, _ in entries if p.is_file())

    await _upload(http, url_for(host, port, "/Upload"), entries, total, transfer_id,
                  on_event, target)
    for p in paths:
        on_event("file_sent", {"file": p.name})
    on_event("done", {"to": target, "files": len(paths)})


async def _upload(http, url, entries, total, transfer_id, on_event, target) -> None:
    """The archive, watched: what counts as progress is what the receiver has
    confirmed. The system takes megabytes into its buffers long before they go
    out, and over a bad link they may never arrive. Only Linux tells us; on
    Windows what we handed over has to do, and only the answer has a time limit."""
    sent = 0
    timeout = aiohttp.ClientTimeout(total=None, sock_read=None if link.LINUX else STALLED)

    async def body():
        nonlocal sent
        chunks = archive.cpio_gzip(entries)
        while (chunk := await asyncio.to_thread(next, chunks, None)) is not None:
            sent += len(chunk)
            yield chunk

    async def post() -> int:
        async with http.post(url, data=body(),
                             headers={"Content-Type": "application/x-cpio",
                                      "TotalBytes": str(total), "TransferID": transfer_id},
                             server_hostname=SERVER_NAME, allow_redirects=False,
                             timeout=timeout) as r:
            return r.status

    def state() -> tuple[int, int]:
        """Bytes that have arrived and packets sent again, for this upload."""
        if not link.LINUX:
            return sent, 0
        transport = http.connector.transport
        now = link.confirmed(transport)
        if now is None:             # closed
            return arrived, again
        if transport is not asked:  # a new connection, the Ask did not go over it
            return now
        return now[0] - before[0], now[1] - before[1]

    asked = http.connector.transport
    before = link.confirmed(asked) or (0, 0)
    begun = moved = time.monotonic()
    arrived = again = 0
    upload = asyncio.ensure_future(post())
    try:
        while not upload.done():
            await asyncio.wait({upload}, timeout=LOOK)
            now, resent = state()
            if now > arrived:
                arrived, again, moved = now, resent, time.monotonic()
                on_event("progress", {"file": "AirDrop", "done": min(arrived, total),
                                      "size": total})
            elif (link.LINUX and not upload.done()
                  and time.monotonic() - moved > STALLED):
                raise TransferError(f"the connection to {target} broke off: nothing has "
                                    f"arrived for {STALLED:.0f} s")
        status = upload.result()
    finally:
        upload.cancel()
        await asyncio.wait({upload}, timeout=1)
        took = time.monotonic() - begun
        log.info("AirDrop: %.1f of %.1f MB in %.1f s (%.2f MB/s)%s", arrived / 1e6,
                 total / 1e6, took, arrived / 1e6 / max(took, 0.001),
                 f", {again} packets sent again" if link.LINUX else "")
    if status != 200:
        raise TransferError(f"upload refused: HTTP {status}")
    on_event("progress", {"file": "AirDrop", "done": total, "size": total})
