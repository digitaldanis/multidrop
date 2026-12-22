# MultiDrop's AirDrop radio

The programs that turn a Wi-Fi card into an AirDrop radio on Windows. (On Linux
the package `multidrop-radio` does this through the kernel's own drivers, see
`packaging/radio-linux/`.)

```
 MultiDrop ── named pipe ── MultiDropRadio.exe   service: takes the card, gives it back
                            (src/multidrop_radio)
                              │ starts
              ┌───────────────┴────────────────┐
     multidrop-awdl.exe  ◄── frames ──►  multidrop-radio.exe
     AWDL: when to be on which           the chip: firmware, rings,
     channel, who is near                sending and receiving
              │                                 │ registers
        awdl0 (Wintun)                   multidrop_card.dll
        network adapter                  driver in user mode
```

| Folder | What | Runs as |
|---|---|---|
| `driver/` | lets one program with system rights use the card's registers and stops the card when that program goes away | UMDF 2 driver |
| `mt7921/`, `mt7925/` | what the chips want to hear (`mt7921/` also drives MT7920 and MT7922); no operating system in there | part of `multidrop-radio` |
| `radio/` | memory for the card, the chips behind one interface (`backend.h`), the server for the frames | `multidrop-radio` |
| `link/` | the protocol between the two programs | both |
| `awdl/` | Apple's protocol: OWL's core with our input and output | `multidrop-awdl` |

The driver knows nothing about Wi-Fi and the chip code nothing about Windows.
**Another chip** means another folder next to `mt7925/`, a `backend_….c` in
`radio/`, its hardware ID in `driver/multidrop_card.inf` and in
`src/multidrop_radio/cards.py`, and its firmware in
`packaging/windows/radio/fetch.py`.

## Building and testing

The programs need GCC (OWL is GNU C). On Linux:

```bash
cmake -S native -B build/native-linux -G Ninja && ninja -C build/native-linux
ctest --test-dir build/native-linux --output-on-failure
```

For Windows, with MinGW-w64 (`g++-mingw-w64-x86-64-posix`):

```bash
cmake -S native -B build/native -G Ninja -DCMAKE_BUILD_TYPE=Release \
  -DCMAKE_TOOLCHAIN_FILE=mingw-w64.cmake
ninja -C build/native
```

On Windows `packaging\windows\radio\build.ps1` then builds the driver and the
setup program. `.github/workflows/radio.yml` does all of it for every change.

**Without a card:** `multidrop-radio serve --card loopback` pretends one; two of
them reach each other with `--air`. `awdl/tests/test_transfer.py` sends files
from one MultiDrop to another that way. `packaging/windows/radio/test_installed.py`
does it between a real Windows, with everything installed, and a Linux in WSL 2.

**With a card, on Linux:** bind it to `vfio-pci` and pass `--device`; the same chip
code then runs against the real thing. It has no Wi-Fi until you bind it back.

## Where it comes from

A lot of this stands on the shoulders of others. Every file says so at its top;
the licence texts are in [THIRD_PARTY_NOTICES.md](../THIRD_PARTY_NOTICES.md).

| Here | From | Licence |
|---|---|---|
| `driver/` | [winawdl](https://github.com/raph559/winawdl) @ 0db7031, `driver/regproxy`, with changes from mtdrop | MIT |
| `mt7921/` | [mtdrop](https://github.com/jp10b/mtdrop) @ 212f171, `driver/mt792x`; registers and sequences from [mt76](https://github.com/openwrt/mt76) @ 0936617 | GPL-3.0-or-later; mt76: BSD-3-Clause-Clear |
| `mt7925/` | [awdl-windows](https://github.com/3esmit/awdl-windows) @ 23d1c6e, `driver/mt7925`, from [Airdrop-for-Windows](https://github.com/Dy1an-Zou/Airdrop-for-Windows) @ b0c3de0; layouts and sequences from mt76 @ 467ae2e | BSD-3-Clause-Clear |
| `link/` | mtdrop, `driver/radiod/radio_link` | MIT |
| `radio/` | our own; what a card needs around the chip code was learned from mtdrop | GPL-3.0-or-later |
| `awdl/owl/` | [OWL](https://github.com/seemoo-lab/owl) in the version of [jedbillyb/owl](https://github.com/jedbillyb/owl) @ b18e466, with mtdrop's changes | GPL-3.0-or-later |
| `awdl/radiotap/` | [radiotap-library](https://github.com/radiotap/radiotap-library) @ 94984dd | ISC |
| `awdl/io/`, `compat/`, `compat-win/` | winawdl `awdl/`, with mtdrop's changes and ours (Linux, our pipe) | GPL-3.0-or-later |

Comments that mention `docs/MT7921-BRINGUP.md`, `docs/FINDINGS.md` or an `F-…`
number mean [mtdrop's documentation](https://github.com/jp10b/mtdrop/tree/main/docs),
which is worth reading.
