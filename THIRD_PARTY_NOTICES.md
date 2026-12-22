# Third-party notices

MultiDrop is licensed under GPL-3.0-or-later (see [LICENSE](LICENSE)). It
contains or builds on the following third-party work.

## Included in this repository

### omdrop-plugin (MIT) – AirDrop backend

The AirDrop receiver/sender in `src/multidrop/backends/airdrop/` is based on
[omdrop-plugin](https://github.com/brentkearney/omdrop-plugin).

```
MIT License

Copyright (c) 2026 Brent Kearney

Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```

### NearDrop (Unlicense) and Google (Apache-2.0) – Quick Share protocol definitions

The `.proto` files in `src/multidrop/backends/quickshare/proto/` were collected by
[NearDrop](https://github.com/grishka/NearDrop) (Unlicense, see
`proto/UNLICENSE-NearDrop`). They originate from Google and carry
"Copyright 2020/2023 Google LLC" and the Apache License 2.0 notice in each file
(<https://www.apache.org/licenses/LICENSE-2.0>). The generated `pb/*_pb2.py`
files are derived from them.

### wireweave (MIT) – web edition transport

The web edition in `pages/` loads [wireweave](https://github.com/AnEntrypoint/wireweave)
from the `pages/vendor/wireweave` submodule (pinned to a commit) for nostr
presence, WebRTC signalling and encrypted relay messages. It also loads
nostr-tools (MIT), xstate (MIT) and qrcode-generator (MIT) from esm.sh at
pinned versions.

```
MIT License

Copyright (c) 2026 AnEntrypoint
```

### The AirDrop radio for Windows – `native/`, `src/multidrop_radio/`

File by file in [native/README.md](native/README.md). In short:

- **mtdrop** (GPL-3.0-or-later), <https://github.com/jp10b/mtdrop>: the MT7921
  chip code, changes to the driver and to the AWDL program, the link between the
  two programs (MIT), and how to lend out a Wi-Fi card on Windows.
- **OWL**, the Open Wireless Link (GPL-3.0-or-later), Copyright (c) 2018 The Open
  Wireless Link Project, Milan Stute, <https://github.com/seemoo-lab/owl>, in the
  version of <https://github.com/jedbillyb/owl>: the AWDL core.
- **winawdl** (`awdl/`: GPL-3.0-or-later; `driver/`: MIT, Copyright (c) 2026
  Raphael Richaud), <https://github.com/raph559/winawdl>: OWL's surroundings on
  Windows, and the driver our own is based on.
- **awdl-windows** and **Airdrop-for-Windows** (these parts: BSD-3-Clause-Clear),
  <https://github.com/3esmit/awdl-windows>,
  <https://github.com/Dy1an-Zou/Airdrop-for-Windows>: the MT7925 chip code.
- **mt76** (BSD-3-Clause-Clear), Copyright (C) 2016 Felix Fietkau, (C) 2019 Lorenzo
  Bianconi, (C) 2019-2023 MediaTek Inc., <https://github.com/openwrt/mt76>:
  registers, message layouts and sequences of both chips.
- **radiotap-library** (ISC), Copyright (c) 2007-2009 Andy Green, Johannes Berg,
  <https://github.com/radiotap/radiotap-library>.

<details>
<summary>MIT (driver of winawdl, Copyright (c) 2026 Raphael Richaud; link of mtdrop)</summary>

```
Permission is hereby granted, free of charge, to any person obtaining a copy
of this software and associated documentation files (the "Software"), to deal
in the Software without restriction, including without limitation the rights
to use, copy, modify, merge, publish, distribute, sublicense, and/or sell
copies of the Software, and to permit persons to whom the Software is
furnished to do so, subject to the following conditions:

The above copyright notice and this permission notice shall be included in all
copies or substantial portions of the Software.

THE SOFTWARE IS PROVIDED "AS IS", WITHOUT WARRANTY OF ANY KIND, EXPRESS OR
IMPLIED, INCLUDING BUT NOT LIMITED TO THE WARRANTIES OF MERCHANTABILITY,
FITNESS FOR A PARTICULAR PURPOSE AND NONINFRINGEMENT. IN NO EVENT SHALL THE
AUTHORS OR COPYRIGHT HOLDERS BE LIABLE FOR ANY CLAIM, DAMAGES OR OTHER
LIABILITY, WHETHER IN AN ACTION OF CONTRACT, TORT OR OTHERWISE, ARISING FROM,
OUT OF OR IN CONNECTION WITH THE SOFTWARE OR THE USE OR OTHER DEALINGS IN THE
SOFTWARE.
```
</details>

<details>
<summary>BSD-3-Clause-Clear (mt76, awdl-windows)</summary>

```
The Clear BSD License

Copyright (C) 2016 Felix Fietkau <nbd@nbd.name>
Copyright (C) 2020, 2023 MediaTek Inc.
All rights reserved.

Redistribution and use in source and binary forms, with or without modification,
are permitted (subject to the limitations in the disclaimer below) provided that
the following conditions are met:

1. Redistributions of source code must retain the above copyright notice, this
   list of conditions and the following disclaimer.
2. Redistributions in binary form must reproduce the above copyright notice,
   this list of conditions and the following disclaimer in the documentation
   and/or other materials provided with the distribution.
3. Neither the name of the copyright holder nor the names of its contributors
   may be used to endorse or promote products derived from this software without
   specific prior written permission.

NO EXPRESS OR IMPLIED LICENSES TO ANY PARTY'S PATENT RIGHTS ARE GRANTED BY THIS
LICENSE. THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS AND CONTRIBUTORS
"AS IS" AND ANY EXPRESS OR IMPLIED WARRANTIES, INCLUDING, BUT NOT LIMITED TO,
THE IMPLIED WARRANTIES OF MERCHANTABILITY AND FITNESS FOR A PARTICULAR PURPOSE
ARE DISCLAIMED. IN NO EVENT SHALL THE COPYRIGHT HOLDER OR CONTRIBUTORS BE LIABLE
FOR ANY DIRECT, INDIRECT, INCIDENTAL, SPECIAL, EXEMPLARY, OR CONSEQUENTIAL
DAMAGES (INCLUDING, BUT NOT LIMITED TO, PROCUREMENT OF SUBSTITUTE GOODS OR
SERVICES; LOSS OF USE, DATA, OR PROFITS; OR BUSINESS INTERRUPTION) HOWEVER CAUSED
AND ON ANY THEORY OF LIABILITY, WHETHER IN CONTRACT, STRICT LIABILITY, OR TORT
(INCLUDING NEGLIGENCE OR OTHERWISE) ARISING IN ANY WAY OUT OF THE USE OF THIS
SOFTWARE, EVEN IF ADVISED OF THE POSSIBILITY OF SUCH DAMAGE.
```
</details>

<details>
<summary>ISC (radiotap-library)</summary>

```
Copyright (c) 2007-2009		Andy Green <andy@warmcat.com>
Copyright (c) 2007-2009		Johannes Berg <johannes@sipsolutions.net>

Permission to use, copy, modify, and/or distribute this software for any
purpose with or without fee is hereby granted, provided that the above
copyright notice and this permission notice appear in all copies.

THE SOFTWARE IS PROVIDED "AS IS" AND THE AUTHOR DISCLAIMS ALL WARRANTIES
WITH REGARD TO THIS SOFTWARE INCLUDING ALL IMPLIED WARRANTIES OF
MERCHANTABILITY AND FITNESS. IN NO EVENT SHALL THE AUTHOR BE LIABLE FOR
ANY SPECIAL, DIRECT, INDIRECT, OR CONSEQUENTIAL DAMAGES OR ANY DAMAGES
WHATSOEVER RESULTING FROM LOSS OF USE, DATA OR PROFITS, WHETHER IN AN
ACTION OF CONTRACT, NEGLIGENCE OR OTHER TORTIOUS ACTION, ARISING OUT OF
OR IN CONNECTION WITH THE USE OR PERFORMANCE OF THIS SOFTWARE.
```
</details>

## Used as reference only (no code copied)

[OpenDrop](https://github.com/seemoo-lab/opendrop) (GPL-3.0),
[rquickshare](https://github.com/Martichou/rquickshare) (GPL-3.0),
[LocalSend protocol](https://github.com/localsend/protocol),
[UxPlay](https://github.com/FDH2/UxPlay) (GPL-3.0).

## Separate programs (not included, run as their own processes)

- An installed [Owly](https://github.com/t4t5/owly) (MIT) or
  [omdrop-owl](https://github.com/t4t5/omdrop-owl) / [OWL](https://github.com/seemoo-lab/owl)
  (GPL-3.0-or-later; omdrop-awdl tools GPL-2.0-only) – AirDrop radio on Linux in
  place of our package `multidrop-radio`.
- [doubletake](https://github.com/omarroth/doubletake) (LGPL-3.0-or-later) –
  AirPlay mirroring, downloaded by `tools/fetch-doubletake.sh`.
- PipeWire (MIT) – AirPlay audio via `libpipewire-module-raop-discover`.

## Bundled in MultiDrop.exe (Windows build)

Python (PSF-2.0), aiohttp and its dependencies (Apache-2.0 / MIT),
cryptography (Apache-2.0 or BSD-3-Clause), protobuf (BSD-3-Clause),
python-zeroconf (LGPL-2.1-or-later), segno (BSD-3-Clause), pystray (LGPL-3.0),
Pillow (MIT-CMU), PyInstaller bootloader (GPL-2.0 with bootloader exception).
Their license texts are available from the respective projects; the complete
source of MultiDrop is in this repository.

## Bundled in MultiDrop-Setup.exe for screen mirroring (`{app}\mirror`)

- [doubletake](https://github.com/omarroth/doubletake) (LGPL-3.0-or-later),
  built from release v0.5.0 with MultiDrop's
  `packaging/windows/doubletake/windows-support.patch`; its license files are
  installed next to it. It runs as its own process.
- [GStreamer](https://gstreamer.freedesktop.org/) 1.28 runtime, a subset of the
  official MSVC build: GStreamer and its plugins (LGPL-2.1-or-later), GLib
  (LGPL-2.1-or-later), x264 (GPL-2.0-or-later), OpenH264 (BSD-2-Clause) and the
  libraries they link. Sources: <https://gstreamer.freedesktop.org/src/> and
  the [cerbero](https://gitlab.freedesktop.org/gstreamer/cerbero) build recipes.

## Bundled in MultiDrop-AirDrop-Setup.exe (and with it in MultiDrop-Setup.exe)

- The programs and the driver built from `native/`, and Python (PSF-2.0) with the
  PyInstaller bootloader (GPL-2.0 with bootloader exception).
- [Wintun](https://www.wintun.net/) 0.14.1 by WireGuard LLC: the signed
  `wintun.dll`, unchanged, under its Prebuilt Binaries License (installed as
  `licenses\wintun.txt`).
- Firmware for MediaTek MT7920, MT7921, MT7922 and MT7925, unchanged from
  [linux-firmware](https://gitlab.com/kernel-firmware/linux-firmware), Copyright
  MediaTek Inc., under the licence installed next to it (`LICENCE.mediatek`).

## multidrop-radio (.deb and .rpm)

[Owly](https://github.com/t4t5/owly) 0.5.0 (MIT), Copyright (c) 2026 T4T5, built
from its unchanged source by `packaging/radio-linux/build.sh`; its licence is
installed in `/usr/share/doc/multidrop-radio`. The Rust crates it links are
listed in its `Cargo.lock` (MIT, Apache-2.0 and similar).

## Bundled in the .deb package

Pure-Python copies in `/usr/lib/multidrop/vendor`: protobuf (BSD-3-Clause),
aiohttp, multidict, yarl, frozenlist, propcache, aiosignal, aiohappyeyeballs
(Apache-2.0); their license files are kept in the `*.dist-info` directories.
All other libraries come from the distribution.

## Trademarks

AirDrop and AirPlay are trademarks of Apple Inc., Quick Share of Google LLC /
Samsung Electronics. MultiDrop is not affiliated with or endorsed by them.
