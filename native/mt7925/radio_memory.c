/* SPDX-License-Identifier: BSD-3-Clause-Clear */
#include "radio_memory.h"

static uint32_t take(mt_rx_bank *out, uint32_t count, uint8_t *view, const uint32_t *bus, uint32_t next) {
    uint32_t i;
    for (i = 0; i < count; ++i, ++next) {
        out[i].virtual_address = view + (uintptr_t)next * MT_PAGE_BYTES;
        out[i].address = bus[next];
        out[i].bytes = MT_PAGE_BYTES;
    }
    return next;
}

int mt_radio_memory_prepare(mt_radio_memory *m, uint8_t *view, const uint32_t *bus,
    uint32_t pages, mt_mcu_runtime *r, const mt_pcie_io *io) {
    mt_rx_bank mcu, rx, tx;
    uint32_t next = 0, i;
    int error;
    if (!m || !view || !bus || !r || !io || pages < MT_MEMORY_PAGES) return MT_INVALID;
    for (i = 0; i < MT_MEMORY_PAGES; ++i)
        if (!bus[i] || (bus[i] & (MT_PAGE_BYTES - 1u))) return MT_INVALID;
    next = take(&mcu, 1, view, bus, next);
    next = take(m->mcu, MT_MCU_BANK_COUNT, view, bus, next);
    next = take(&rx, 1, view, bus, next);
    next = take(m->rx, MT_DATA_RX_ENTRIES, view, bus, next);
    next = take(&tx, 1, view, bus, next);
    (void)take(m->tx, MT_DATA_TX_TOKENS, view, bus, next);
    error = mt_runtime_prepare(r, io, (mt_desc *)(void *)mcu.virtual_address, mcu.address,
        MT_PAGE_BYTES, m->mcu, MT_MCU_BANK_COUNT);
    if (!error) error = mt_runtime_prepare_data_rx(r, (mt_desc *)(void *)rx.virtual_address,
        rx.address, MT_PAGE_BYTES, m->rx, MT_DATA_RX_ENTRIES);
    if (!error) error = mt_runtime_prepare_data_tx(r, &m->queue, (mt_desc *)(void *)tx.virtual_address,
        tx.address, MT_PAGE_BYTES, m->tx, MT_DATA_TX_TOKENS, m->states, m->slots);
    return error;
}
