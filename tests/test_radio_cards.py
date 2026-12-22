"""Which card is which: the PCI IDs, the driver's INF, the installer and the firmware agree."""

import re
from pathlib import Path

import pytest

from multidrop_radio.cards import CHIPS, chip_of
from multidrop_radio.system import FAMILY, FIRMWARE

ROOT = Path(__file__).parents[1]


@pytest.mark.parametrize(("device", "chip"), [
    ("7961", "mt7921"), ("0608", "mt7921"), ("7922", "mt7922"), ("0616", "mt7922"),
    ("7920", "mt7920"), ("7925", "mt7925"), ("7902", ""), ("7927", "")])
def test_chip_of(device, chip):
    assert chip_of(rf"PCI\VEN_14C3&DEV_{device}&SUBSYS_E0C617AA&REV_00\4&1") == chip
    assert chip_of(rf"PCI\VEN_8086&DEV_{device}&SUBSYS_E0C617AA&REV_00\4&1") == ""


def test_same_cards_everywhere():
    assert set(CHIPS.values()) == set(FIRMWARE)
    inf = (ROOT / "native/driver/multidrop_card.inf").read_text("utf-8")
    assert set(re.findall(r"PCI\\VEN_14C3&(DEV_\w{4})&CC_0280", inf)) == set(CHIPS)
    iss = (ROOT / "packaging/windows/multidrop.iss").read_text("utf-8-sig")
    listed = re.search(r"'\|([0-9A-F|]+)\|'\)", iss)[1]
    assert {f"DEV_{d}" for d in listed.split("|")} == set(CHIPS)
    fetched = (ROOT / "packaging/windows/radio/fetch.py").read_text("utf-8")
    assert all(f"/{name}" in fetched for pair in FIRMWARE.values() for name in pair)
    names = re.search(r"--card <([^>]+)>", (ROOT / "native/radio/main.c").read_text("utf-8"))[1]
    assert {FAMILY.get(chip, chip) for chip in FIRMWARE} <= set(names.split("|"))
