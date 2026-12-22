/* SPDX-License-Identifier: BSD-3-Clause-Clear */
#ifndef MT7925_RADIO_MEMORY_H
#define MT7925_RADIO_MEMORY_H
#include "mcu_runtime.h"

/* All memory the chip may touch, as one table of 4 KiB pages:
 *   MCU descriptors | command, download, event slots | RX descriptors | RX slots |
 *   TX descriptors | TX slots */
#define MT_MEMORY_PAGES (3u + MT_MCU_BANK_COUNT + MT_DATA_RX_ENTRIES + MT_DATA_TX_TOKENS)

/* Zero-initialized, stable, and alive for as long as the pages are. */
typedef struct mt_radio_memory {
    mt_rx_bank mcu[MT_MCU_BANK_COUNT];
    mt_rx_bank rx[MT_DATA_RX_ENTRIES];
    mt_rx_bank tx[MT_DATA_TX_TOKENS];
    mt_raw_tx queue;
    uint32_t states[MT_DATA_TX_TOKENS], slots[MT_DATA_TX_ENTRIES];
} mt_radio_memory;

/* `view` is where the pages are mapped, one after the other; `bus[i]` is the
 * bus address of page i. The pages may lie anywhere below 4 GiB. Touches no
 * register. The caller keeps the pages until the chip's DMA has stopped. */
MT_API int mt_radio_memory_prepare(mt_radio_memory *, uint8_t *view,
    const uint32_t *bus, uint32_t pages, mt_mcu_runtime *, const mt_pcie_io *);
#endif
