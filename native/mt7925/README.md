# MediaTek MT7925

The chip in portable C: firmware start, rings, sending, receiving, changing the
channel. It gets its registers and memory from `../radio/backend_mt7925.c` and
is tested against a pretended chip (`test/fake_chip.c`).

Taken from [awdl-windows](https://github.com/3esmit/awdl-windows) @ 23d1c6e
(`driver/mt7925`), which has it from
[Airdrop-for-Windows](https://github.com/Dy1an-Zou/Airdrop-for-Windows) @ b0c3de0.
Licence: BSD-3-Clause-Clear, see [LICENSE](LICENSE). The register layouts and
sequences are those of [mt76](https://github.com/openwrt/mt76) @
`467ae2e3f190baf737e15e318906da0dc7d0ab91` by Felix Fietkau, MediaTek and others:

| Files | mt76 |
|---|---|
| `core`, `pcie_mcu`, `mcu_runtime` | `mt7925/mcu.c`, `mt76_connac_mcu.h`: commands to the firmware |
| `firmware` | `mt76_connac_mcu.c`, `mt792x_core.c`: loading and starting it |
| `chip_control`, `tx_init` | `mt792x_core.c`, `mt792x_dma.c`, `mt7925/pci.c`: ownership, reset, DMA |
| `rx_ring`, `raw_tx` | `dma.h`, `dma.c`: descriptors and rings |
| `raw_rx` | `mt7925/mac.c`, `mt76_connac3_mac.h`, `mt792x.h`: received frames |
| `nic_caps`, `clc_power`, `regulatory`, `efuse_type` | what the card can do, power and countries |
