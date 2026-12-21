"""AirPlay audio: speakers as PipeWire outputs."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
from pathlib import Path

from .common import runtime_dir

RAOP_CONF = """# multidrop: AirPlay speakers as PipeWire sinks (separate client process,
# like filter-chain; the session's own PipeWire is not restarted).
context.properties = { log.level = 2 }
context.spa-libs = {
    audio.convert.* = audioconvert/libspa-audioconvert
    support.*       = support/libspa-support
}
context.modules = [
    { name = libpipewire-module-rt flags = [ ifexists nofail ] }
    { name = libpipewire-module-protocol-native }
    { name = libpipewire-module-client-node }
    { name = libpipewire-module-adapter }
    { name = libpipewire-module-raop-discover }
]
"""
RAOP_PREFIX = "raop_sink."


def parse_sinks(dump: list) -> tuple[list[dict], str, str]:
    """pw-dump -> (AirPlay sinks, default sink name, configured default JSON)."""
    sinks, default, configured = [], "", ""
    for o in dump:
        props = (o.get("info") or {}).get("props") or {}
        if o.get("type") == "PipeWire:Interface:Node" and props.get("media.class") == "Audio/Sink" \
                and str(props.get("node.name", "")).startswith(RAOP_PREFIX):
            sinks.append({"id": o["id"], "node": props["node.name"],
                          "name": props.get("node.description") or props["node.name"]})
        if o.get("type") == "PipeWire:Interface:Metadata" \
                and (o.get("props") or {}).get("metadata.name") == "default":
            for m in o.get("metadata") or []:
                if m.get("key") == "default.audio.sink":
                    default = (m.get("value") or {}).get("name", "")
                elif m.get("key") == "default.configured.audio.sink":
                    configured = json.dumps(m.get("value"))
    sinks.sort(key=lambda d: d["name"].lower())
    return sinks, default, configured


class Speakers:
    """AirPlay speakers via PipeWire's raop-discover in our own pipewire
    process; choosing one makes it the default output (wpctl), "Dieser PC"
    restores the previously configured default (pw-metadata)."""

    def __init__(self):
        self.ok = all(shutil.which(t) for t in ("pipewire", "pw-dump", "wpctl", "pw-metadata"))
        self.proc: subprocess.Popen | None = None
        self.previous: str | None = None    # configured default before we switched
        self._configured = ""
        self.conf = runtime_dir() / "airplay-audio.conf"

    def running(self) -> bool:
        """Ours, or one left by an earlier app instance (no duplicate sinks)."""
        if self.proc is not None and self.proc.poll() is None:
            return True
        want = str(self.conf).encode()
        for proc in Path("/proc").iterdir():
            if not proc.name.isdigit():
                continue
            try:
                if proc.stat().st_uid == os.getuid() and \
                        want in (proc / "cmdline").read_bytes().split(b"\0"):
                    return True
            except OSError:
                continue
        return False

    def ensure(self, log_dir: Path) -> None:
        if self.running():
            return
        conf = self.conf
        conf.parent.mkdir(parents=True, exist_ok=True)
        conf.write_text(RAOP_CONF)
        log_dir.mkdir(parents=True, exist_ok=True)
        with open(log_dir / "airplay-audio.log", "ab") as log:
            self.proc = subprocess.Popen(["pipewire", "-c", str(conf)], stdin=subprocess.DEVNULL,
                                         stdout=log, stderr=subprocess.STDOUT,
                                         start_new_session=True)

    def state(self) -> tuple[list[dict], str]:
        out = subprocess.run(["pw-dump"], capture_output=True, timeout=10).stdout
        sinks, default, configured = parse_sinks(json.loads(out or b"[]"))
        self._configured = configured
        return sinks, default

    def play_on(self, sink: dict) -> None:
        if self.previous is None:
            self.state()
            self.previous = self._configured or ""
        subprocess.run(["wpctl", "set-default", str(sink["id"])], check=True, timeout=10)

    def back_to_pc(self) -> None:
        if self.previous:
            subprocess.run(["pw-metadata", "-n", "default", "0", "default.configured.audio.sink",
                            self.previous, "Spa:String:JSON"], capture_output=True, timeout=10)
        else:
            subprocess.run(["pw-metadata", "-n", "default", "-d", "0",
                            "default.configured.audio.sink"], capture_output=True, timeout=10)
        self.previous = None

    def volume(self, sink_id: int, value: float | None = None) -> float:
        if value is not None:
            subprocess.run(["wpctl", "set-volume", str(sink_id), f"{value:.2f}"], timeout=10)
            return value
        out = subprocess.run(["wpctl", "get-volume", str(sink_id)], capture_output=True,
                             text=True, timeout=10).stdout     # "Volume: 0.40"
        try:
            return float(out.split()[1])
        except (IndexError, ValueError):
            return 1.0

    def stop(self) -> None:
        if self.previous is not None:
            self.back_to_pc()
        if self.proc is not None and self.proc.poll() is None:
            self.proc.terminate()
            try:
                self.proc.wait(5)
            except subprocess.TimeoutExpired:
                self.proc.kill()
