"""AirDrop on Windows: which radio is there, and is it running?

MultiDrop has no AWDL radio of its own on Windows. Windows Wi-Fi drivers
cannot send AWDL, so a separate radio program has to take over the Wi-Fi card
with its own driver and provide the `awdl0` adapter (docs/WINDOWS-AIRDROP.md).
MultiDrop never starts, stops or installs such a program. It only looks:
`multidrop airdrop check` lists the network cards and says for which of them a
radio program is known, and whether `awdl0` is up right now. While it is up,
the running MultiDrop serves AirDrop on it (config `airdrop.follow`).
"""

from __future__ import annotations

import asyncio
import json
import re
import subprocess

from multidrop.backends.airdrop import netif
from multidrop.config import Config

# Programs that provide awdl0 on Windows, by the card they drive. Each is a
# separate project with its own installer, licence and risks.
RADIOS = {
    "pci:10ec:c852": {"card": "Realtek RTL8852CE", "program": "winawdl",
                      "url": "https://github.com/raph559/winawdl"},
    "pci:14c3:7961": {"card": "MediaTek MT7921", "program": "mtdrop",
                      "url": "https://github.com/jp10b/mtdrop"},
}

_ID = re.compile(r"^(PCI|USB)\\V(?:EN|ID)_([0-9A-F]{4})&(?:DEV|PID)_([0-9A-F]{4})", re.I)
_LIST_CARDS = ("Get-PnpDevice -Class Net -PresentOnly | "
               "Select-Object FriendlyName,InstanceId | ConvertTo-Json -Compress")


def parse_cards(text: str) -> list[dict]:
    """Physical network cards from Get-PnpDevice's JSON (one object or a list)."""
    try:
        data = json.loads(text) if text.strip() else []
    except ValueError:
        return []
    cards = []
    for item in data if isinstance(data, list) else [data]:
        if not isinstance(item, dict):
            continue
        m = _ID.match(str(item.get("InstanceId") or ""))
        if not m:
            continue                    # virtual adapters (Wintun, VPN, Hyper-V)
        card_id = f"{m[1]}:{m[2]}:{m[3]}".lower()
        card = {"name": str(item.get("FriendlyName") or card_id), "id": card_id}
        if card_id in RADIOS:
            card["radio"] = RADIOS[card_id]
        if card not in cards:
            cards.append(card)
    return cards


def list_cards() -> list[dict]:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _LIST_CARDS],
                           capture_output=True, text=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_cards(r.stdout) if r.returncode == 0 else []


def summary(cards: list[dict], interface: netif.Interface | None, name: str = "awdl0") -> str:
    if interface is not None:
        return (f"{name} is up ({interface.scoped}): the running MultiDrop serves AirDrop on it.")
    known = [c for c in cards if "radio" in c]
    if known:
        r = known[0]["radio"]
        return (f"{known[0]['name']}: {r['program']} ({r['url']}) can provide {name} for this "
                f"card. Install it and turn its radio on; AirDrop then appears in MultiDrop.")
    return ("No card with a known AWDL radio program. AirDrop needs Apple's AWDL link, which "
            "Windows Wi-Fi drivers cannot send. See docs/WINDOWS-AIRDROP.md.")


def probe(cfg: Config, cards: list[dict] | None = None) -> dict:
    name = cfg.airdrop.interface
    interface = netif.find(name)
    cards = list_cards() if cards is None else cards
    return {"backend": "external", "interface": name, "present": interface is not None,
            "address": interface.scoped if interface else None,
            "hardware": any("radio" in c for c in cards), "cards": cards,
            "say": summary(cards, interface, name)}


async def command(args, cfg: Config) -> int:
    if args.airdrop_command == "run":
        print("On Windows MultiDrop does not start a radio itself. Turn on your AWDL radio "
              "program: while its awdl0 adapter exists, the running MultiDrop serves AirDrop.\n"
              "`multidrop airdrop check` shows what is there.")
        return 2
    result = await asyncio.to_thread(probe, cfg)
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result["present"] else 1
