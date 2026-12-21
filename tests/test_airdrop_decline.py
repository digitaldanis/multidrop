"""AirDrop receiver, on loopback: the decline status iPhones understand."""

import plistlib

import aiohttp
import pytest

from multidrop.backends.airdrop.server import AirDropServer


class Events(list):
    def __call__(self, event, details):
        self.append((event, details))

    def of(self, name):
        return [d for e, d in self if e == name]


@pytest.fixture
async def receiver(tmp_path):
    from multidrop.backends.localsend.identity import Identity
    events = Events()
    decision = {"accept": True}

    async def on_offer(offer):
        return {f.id for f in offer.files} if decision["accept"] else set()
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

    yield server, ask, decision, tmp_path / "in", events
    await http.close()
    await server.stop()


async def test_decline_answers_401(receiver):
    """iOS shows "Declined" for 401 and keeps "Waiting" for 403 (mtdrop F-026)."""
    _, ask, decision, _, events = receiver
    decision["accept"] = False
    assert await ask() == 401
    assert events.of("rejected")
