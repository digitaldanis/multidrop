# MediaTek MT7921

The chip in portable C behind a small interface (`include/mt792x/hal.h`):
firmware start in stages, monitor mode on one channel with changing channels,
sending with a report for each frame, and an orderly end. It never looks at an
operating system header; registers, time and memory come from
`../radio/backend_mt7921.c`.

Taken from [mtdrop](https://github.com/jp10b/mtdrop) @ 212f171
(`driver/mt792x`, GPL-3.0-or-later). Registers and sequences are those of
[mt76](https://github.com/openwrt/mt76) @ 0936617 (BSD-3-Clause-Clear, see
[LICENSE.mt76](LICENSE.mt76)).

What it takes care of:

- Everything the card may touch is one region of memory, and
  `mt792x_dma_bus()` in `src/layout.c` is the only place that makes an address
  for the card. It refuses anything outside.
- Interrupts stay off. A register that reads as all ones means the card is
  gone: nothing is written any more.
- Firmware files are checked completely before the first register access.
- It only sends on 2.4 GHz channels 1–13 and 5 GHz channels 36–48, so AirDrop
  runs on channel 44 or 6 with it, never on 149.

`test/` has a pretended chip that complains about every mistake it can see and
can break in many ways. `mt792x_tests <part of a name>` runs single tests;
`MT792X_FW_DIR=<folder>` adds one with the real firmware files.
