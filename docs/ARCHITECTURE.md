# MultiDrop: architecture

Goal: one tool for nearby sharing in both directions with **Quick Share**
(Android/Samsung), **LocalSend**, **AirDrop** and **AirPlay**, a common service
and CLI, and native-feeling apps on Linux and Windows. Research notes:
[RESEARCH.md](RESEARCH.md).

## Overview

```
                ┌──────────────── user space (no root) ───────────────────────┐
 Desktop app ──►│ multidropd  (asyncio; systemd --user or started by the app)  │
 (GTK, Linux)   │  ├─ core: config, accept policy, transfers, download folder, │
 Tray app ─────►│  │        history, desktop notifications (Linux)            │
 (Windows)      │  ├─ API: HTTP/JSON on a Unix socket (Linux) and the web UI   │
 Web UI, CLI ──►│  │       on 127.0.0.1 (token, Host and Origin checks)        │
                │  └─ backends (common interface multidrop.core.Backend)      │
                │      ├─ localsend   UDP multicast + HTTPS                   │
                │      ├─ quickshare  mDNS (zeroconf) + TCP/UKEY2, BLE wake-up │
                │      └─ airdrop     HTTPS on awdl0, BLE wake-up              │
                └───────────────────────────────┬─────────────────────────────┘
                                                │ multidrop.radio
                ┌───────────────────────────────▼─────────────────────────────┐
                │ AWDL radio: a system service of its own → awdl0              │
                │   Linux: multidrop-radio (owlyd; D-Bus lease, polkit)        │
                │   Windows: MultiDropRadio (local pipe) + native/             │
                │   gives the Wi-Fi card back by itself after every session    │
                └─────────────────────────────────────────────────────────────┘

 Linux desktop app, separate engines (own processes, user space):
   AirPlay screen mirroring → doubletake (-daemonize, JSON socket)
   AirPlay audio            → pipewire -c (libpipewire-module-raop-discover) + wpctl
```

### Backend interface (`src/multidrop/core.py`)

Every protocol implements `Backend`:

- `start(on_offer, on_event)`: become visible and accept transfers.
  `on_offer(IncomingOffer) -> set[file_id]` decides (dialog, auto-accept, PIN …).
- `discover(timeout) -> list[Device]`
- `send(device, paths, on_event)`
- `stop()`

Protocol-independent rules live in the core: `IncomingFileWriter` writes to
`*.part`, checks announced size and SHA-256, prevents path traversal
(`safe_relative_path`), never overwrites and renames only at the end – the same
safety rules for AirDrop, Quick Share and LocalSend.

### Service and front ends

- `multidropd` (`src/multidrop/daemon/`): `service.py` (offers, jobs, events,
  devices kept for 90 s across scans), `api.py` (HTTP API), `notify.py` (D-Bus
  notifications with Accept/Decline), `web/` (browser UI).
- `daemon/airdrop.py` is the AirDrop switch: it chooses a radio, starts it for
  some minutes, runs the AirDrop backend on `awdl0` and undoes both when the
  time is up, the radio is lost or MultiDrop ends. Every radio is a
  `multidrop.radio.Radio` (`probe`, `start`, `stop`, `alive`, `announce`).
- The CLI talks to a running `multidropd` (`cli_daemon.py`) or runs the
  backends itself (`--direct`).
- **Linux desktop app** (`desktop.py`, `gtkapp/`): GTK 4/libadwaita under the system Python
  (stdlib + gi only), a StatusNotifierItem with dbusmenu in the top bar, device
  bubbles with drag and drop, AirDrop on and off, AirPlay mirroring and audio.
  Fallbacks for GTK ≥ 4.6 / libadwaita ≥ 1.1.
- **Windows app** (`windows.py`): the service on a thread, a pystray tray icon,
  the web UI in its own window (`win_window.py`, Edge WebView2 via pywebview;
  the page gets settings, AirPlay audio and a first-start welcome through
  `window.pywebview.api`; browser as fallback), Windows notifications for incoming offers.
  `winshell.py`: per-user autostart (HKCU Run key) and the Explorer "Send to"
  shortcut; a second start with files hands them to the running instance
  (`/api/selection`), where the UI sends them on a click. The CLI reaches the
  service over 127.0.0.1 with the token (no Unix socket on Windows).
  AirPlay audio: `raop.py` speaks RAOP (AirPlay 1) itself, `win_audio.py`
  records the default output with WASAPI loopback (window or tray *Play audio
  on*). Screen mirroring: `win_mirror.py` runs doubletake's Windows build
  (`packaging/windows/doubletake/windows-support.patch`: d3d11 desktop capture,
  Quick Sync/AMF/NVENC/Media Foundation encoders, WASAPI loopback audio) from
  `{app}\mirror` with a private, trimmed GStreamer
  (`packaging/windows/make_mirror_pack.py`). Python has no AF_UNIX on Windows,
  so doubletake listens on loopback TCP and publishes address and token in an
  owner-only control file; every request carries the token. Built into `MultiDrop.exe` with PyInstaller by GitHub Actions, and into
  the per-user installer `MultiDrop-Setup.exe` with Inno Setup
  (`packaging/windows/multidrop.iss`, checked by `test-installer.ps1`).
- Configuration: `~/.config/multidrop/config.toml`; downloads to
  `~/Downloads/multidrop`; keys and identities under
  `~/.local/share/multidrop/<protocol>/` (mode 0600).

### Quick Share discovery details

- The service announces `_FC9F5ED42C8A._tcp` only on a real network address,
  waits while Wi-Fi reconnects and re-announces when the address changes.
- A long-lived browser on the announcement socket hears phones between scans
  (some phones answer only when a router's mDNS gateway asks).
- Queries are additionally answered by unicast, and one-shot queries from
  mDNS gateways get RFC 6762 §6.7 legacy-unicast answers (same id, question
  repeated, TTL ≤ 10 s); the service re-announces when a phone starts searching.
- Samsung phones ignore the BLE wake-up, so sending to them uses the QR-code
  flow (the phone scans, then advertises a token from the code).

## Language: Python 3.11+ (asyncio)

- Templates and specs are Python or language-neutral: opendrop (GPL-3),
  omdrop-plugin (MIT), NearDrop's Quick Share spec (Unlicense).
- Everything installs without root as wheels: `aiohttp`, `cryptography`,
  `protobuf`, `zeroconf`, `dbus-fast` (Linux only).
- Python is fast enough here: AirDrop over OWL ≈ 0.5–1.3 MB/s, LAN transfers
  tens of MB/s.
- AWDL needs exact timing, so it lives in programs of its own: owlyd (Rust) on
  Linux, `native/` (C) on Windows.

License: **GPL-3.0-or-later** – code from opendrop (GPL-3) and omdrop-plugin
(MIT) can be used; GPL-2.0-only code cannot, so none of it is
in here (nekodrop and the `radio/` folders of winawdl and awdl-windows, for
example).

## Upstream

| Upstream | Use |
|---|---|
| LocalSend protocol | own implementation from the specification |
| NearDrop `PROTOCOL.md` + `.proto` | `.proto` files (Unlicense), generated `_pb2.py`, own implementation |
| rquickshare | reference (BLE wake-up, re-announce, edge cases) |
| omdrop-plugin | basis of the AirDrop backend (MIT, attributed) |
| opendrop | reference for sending via AirDrop |
| Owly | radio service on Linux, D-Bus API `io.github.t4t5.Owly.Radio1`; `packaging/radio-linux/build.sh` builds it from a fixed commit as our package `multidrop-radio` |
| omdrop-owl | older radio helper `omdrop-discoverable start/stop/status/probe`, used as installed |
| mtdrop, awdl-windows, winawdl, OWL, mt76 | the radio on Windows, file by file in [native/README.md](../native/README.md) |
| doubletake | AirPlay mirroring engine, driven over its daemon socket; Windows build from a patch in `packaging/windows/doubletake/` |

## Privileged part (AWDL), kept separate

- The **only** privileged component is the radio's own service or helper; it
  takes fixed commands only (start for N seconds, stop, state). On Windows
  MultiDrop checks that the pipe belongs to the system or an administrator.
- AirDrop belongs to the connection that turned it on: if MultiDrop crashes, the
  card goes back. "The card is taken" is on disk before the card is touched, so
  the Windows service also gives it back after a power cut
  (`src/multidrop_radio/session.py`).
- The Windows driver is signed with a certificate made on that PC; the key is
  deleted right after (`packaging/windows/radio/setup.ps1`).
- The service speaks AirDrop itself (HTTPS on `awdl0`) as a normal user.
- Some cards share the station's channel, which must be 6, 44 or 149. Only if
  that is what stands in the way (`Probe.wrong_channel`), `wifi_channel.py` moves to the same network's access point on such a channel
  for the session (temporary NetworkManager profile with band/channel/BSSID
  pinned) after starting a `systemd-run --user` safety timer that restores the
  original profile even if MultiDrop dies.

## Code layout

```
src/multidrop/
  core.py                 Device, IncomingOffer, Backend ABC, safe file writer
  config.py               TOML configuration
  cli.py, cli_daemon.py   multidrop devices|send|receive|share|info|ui|airdrop
  daemon/                 multidropd: service.py, airdrop.py, api.py, client.py, notify.py, web/
  desktop.py, gtkapp/     Linux desktop app (GTK 4, tray, AirDrop, AirPlay)
  windows.py              Windows app (service, tray icon)
  win_window.py           Windows app window (WebView2) and its desktop API
  winshell.py             Windows autostart and Explorer "Send to"
  raop.py, win_audio.py   AirPlay audio sender (RAOP) and Windows loopback capture
  radio/                  AWDL radios behind one interface: owly, omdrop, own (Windows)
  airdrop_cli.py          multidrop airdrop check|on|off|run
  wifi_channel.py         temporary Wi-Fi channel move for AirDrop
  airplay_scan.py         AirPlay receiver capabilities from mDNS (features bits)
  backends/localsend/     identity, protocol, discovery, server, client, webshare
  backends/quickshare/    proto/pb, crypto (UKEY2, SecureMessage), frames,
                          connection, inbound, outbound, mdns, ble, qr
  backends/airdrop/       server, client, archive, http, mdns, ble
src/multidrop_radio/      Windows service that lends out the Wi-Fi card (standard library only)
native/                   the radio for Windows in C, see native/README.md
tools/
  install-desktop.sh      Linux install (venv, launcher, autostart, file managers)
  fetch-doubletake.sh     pinned doubletake download (SHA-256) or source build
  dev/                    gen_proto.sh, rquickshare/LocalSend interop, UI smoke test,
                          Windows click test (win_click_test.py, run_on_hidden_desktop.py)
data/                     icons (SVG, PNG, ICO), systemd user unit
packaging/windows/        PyInstaller entry point, Inno Setup installer and its test
packaging/windows/radio/  AirDrop radio: build, setup program and its tests
packaging/radio-linux/    multidrop-radio as .deb and .rpm
tests/                    unit, loopback, interop and CLI tests
```
