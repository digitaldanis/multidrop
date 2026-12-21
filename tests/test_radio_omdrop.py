"""omdrop-owl's helper as the AirDrop radio, with a fake helper: no root, no Wi-Fi."""

import json
import sys

import pytest

from multidrop.config import AirDropConfig
from multidrop.core import TransferError
from multidrop.radio import omdrop

pytestmark = pytest.mark.skipif(sys.platform != "linux", reason="omdrop-owl is Linux only")


@pytest.fixture
def helper(tmp_path, monkeypatch):
    helper, log, state = (tmp_path / n for n in ("omdrop-discoverable", "calls", "state.json"))
    state.write_text(json.dumps({"visible": False}))
    helper.write_text(f'''#!{sys.executable}
import json, os, sys
from pathlib import Path
with open(os.environ["RADIO_CALLS"], "a") as f:
    f.write(" ".join(sys.argv[1:]) + "\\n")
state = json.loads(Path(os.environ["RADIO_STATE"]).read_text())
if sys.argv[1] == "probe":
    if "/usr/sbin" not in os.environ["PATH"].split(":"):
        state["missing"] = [{{"id": "hardware", "say": "no iw"}}]
    print(json.dumps({{"backend": "owl", "hardware": True, "missing": state.get("missing", [])}}))
elif sys.argv[1] == "status":
    print(json.dumps({{"visible": state["visible"]}}))
elif sys.argv[1] == "start":
    sys.exit(state.get("start_code", 0))
''')
    helper.chmod(0o755)
    pkexec = tmp_path / "pkexec"
    pkexec.write_text('#!/bin/sh\nexec "$@"\n')
    pkexec.chmod(0o755)
    monkeypatch.setenv("PATH", f"{tmp_path}:/usr/bin:/bin")
    monkeypatch.setenv("RADIO_CALLS", str(log))
    monkeypatch.setenv("RADIO_STATE", str(state))
    monkeypatch.setattr(omdrop, "HELPER", helper)
    return log, state


async def test_start_and_stop(helper):
    log, _ = helper
    radio = omdrop.OmdropRadio()
    assert (await radio.probe()).ready          # finds /usr/sbin/iw although PATH lacks it
    await radio.start(600)
    await radio.stop()
    await radio.stop()
    assert log.read_text().splitlines() == ["probe --json", "status --json", "start 600", "stop"]


@pytest.mark.parametrize("state, error", [
    ({"visible": True}, "already on"),
    ({"visible": False, "start_code": 5}, "another program"),
    ({"visible": False, "start_code": 3}, r"failed \(3\)"),
])
async def test_a_foreign_or_failed_radio_is_not_stopped(helper, state, error):
    log, path = helper
    path.write_text(json.dumps(state))
    radio = omdrop.OmdropRadio()
    with pytest.raises(TransferError, match=error):
        await radio.start(600)
    await radio.stop()
    assert "stop" not in log.read_text().splitlines()


async def test_probe_tells_what_is_in_the_way(helper):
    _, path = helper
    path.write_text(json.dumps({"visible": False, "missing": [
        {"id": "radio", "say": "Your Wi-Fi is on 6375 MHz."}]}))
    probe = await omdrop.OmdropRadio().probe()
    assert probe.installed and not probe.ready and probe.wrong_channel
    assert probe.say == "Your Wi-Fi is on 6375 MHz."


async def test_missing_helper(tmp_path, monkeypatch):
    monkeypatch.setattr(omdrop, "HELPER", tmp_path / "missing")
    assert not (await omdrop.OmdropRadio().probe()).installed


def test_the_helper_announces_itself():
    cfg = AirDropConfig()
    omdrop.OmdropRadio().announce(cfg)
    assert cfg.service_id == "mac" and not cfg.mdns
