"""Windows: which Wi-Fi card is in this PC, and can a radio program drive it?"""

from __future__ import annotations

import json
import re
import subprocess

from .base import Probe

NEKODROP = "https://github.com/zheznanohana/nekodrop/releases/latest"

# PCI IDs nekodrop lists as working (docs/COMPATIBILITY.md of 3.6.0; its
# "planned" and "untested" ones are left out). "+": normal Wi-Fi can stay on.
_CARDS = {
    "Intel AX201": ("8086", "02f0 06f0 34f0 3df0 4df0 43f0 a0f0", True),
    "Intel AX200": ("8086", "2723", True),
    "Intel AX203": ("8086", "7740", True),
    "Intel AX210": ("8086", "2725", True),
    "Intel AX211": ("8086", "7af0 7a70 51f0 51f1 54f0 7f70 7e40", True),
    "Intel BE200": ("8086", "272b", False),
    "Intel BE201": ("8086", "a840", True),
    "Intel BE211": ("8086", "e440", True),
    "MediaTek MT7902": ("14c3", "7902", True),
    "MediaTek MT7920": ("14c3", "7920", True),
    "MediaTek MT7921": ("14c3", "7961 0608", False),
    "MediaTek MT7922": ("14c3", "7922 0616", True),
    "MediaTek MT7925": ("14c3", "7925 0717", True),
    "MediaTek MT7927": ("14c3", "7927 6639 0738", False),
    "Realtek RTL8821CE": ("10ec", "c821", False),
    "Realtek RTL8822CE": ("10ec", "c822", False),
    "Realtek RTL8852BE": ("10ec", "b852 b85b", False),
    "Realtek RTL8852CE": ("10ec", "c852", False),
    "Realtek RTL8922AE": ("10ec", "8922", False),
}
SUPPORTED = {f"pci:{vendor}:{device}": (name, keeps_wifi)
             for name, (vendor, devices, keeps_wifi) in _CARDS.items()
             for device in devices.split()}

_ID = re.compile(r"^(PCI|USB)\\V(?:EN|ID)_([0-9A-F]{4})&(?:DEV|PID)_([0-9A-F]{4})", re.I)
_LIST = ("Get-PnpDevice -Class Net -PresentOnly | "
         "Select-Object FriendlyName,InstanceId | ConvertTo-Json -Compress")
_WIRELESS = re.compile(r"wi-?fi|wireless|wlan|802\.11", re.I)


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
        card = {"name": str(item.get("FriendlyName") or card_id), "id": card_id,
                "supported": card_id in SUPPORTED}
        if card not in cards:
            cards.append(card)
    return cards


def list_cards() -> list[dict]:
    try:
        r = subprocess.run(["powershell", "-NoProfile", "-NonInteractive", "-Command", _LIST],
                           capture_output=True, text=True, timeout=30,
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.SubprocessError):
        return []
    return parse_cards(r.stdout) if r.returncode == 0 else []


def missing_radio(cards: list[dict] | None = None) -> Probe:
    """No radio program is installed: say whether one exists for this PC."""
    cards = list_cards() if cards is None else cards
    known = next((c for c in cards if c["supported"]), None)
    if known:
        _, keeps_wifi = SUPPORTED[known["id"]]
        return Probe(say=f"Your {known['name']} can do AirDrop. Windows' own driver cannot, so "
                         "install nekodrop (free, open source) once; MultiDrop then turns "
                         "AirDrop on from here.",
                     card=known["name"], url=NEKODROP, keeps_wifi=keeps_wifi,
                     details={"cards": cards})
    wifi = next((c["name"] for c in cards if _WIRELESS.search(c["name"])), "")
    return Probe(say=(f"There is no AirDrop radio for your {wifi} yet. " if wifi else
                      "This PC has no Wi-Fi card that can do AirDrop. ")
                     + "iPhones reach this PC with the free LocalSend app.",
                 card=wifi, details={"cards": cards})


__all__ = ["SUPPORTED", "list_cards", "missing_radio", "parse_cards"]
