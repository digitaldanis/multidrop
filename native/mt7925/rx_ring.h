/* SPDX-License-Identifier: BSD-3-Clause-Clear */
#ifndef MT7925_RX_RING_H
#define MT7925_RX_RING_H
#include "core.h"

/* One coherent allocation. address is its DMA logical address, not a CPU
 * physical address. Metadata and memory stay immutable/alive until DMA stops. */
typedef struct mt_rx_bank {
    uint8_t *virtual_address;
    uint64_t address;
    uint32_t bytes;
} mt_rx_bank;

/* One packet per descriptor (MCU events or data RX). A packet the chip had to
 * spread over several descriptors (a neighbour's jumbo frame) is dropped whole
 * and counted. Corruption poisons the ring until the platform stops DMA and
 * resets it. The platform owns allocations, lifetime and hardware setup. */
typedef struct mt_rx_ring {
    mt_desc *descriptors;
    uint32_t count, stride, capacity, head, tail;
    int fault;
    const mt_rx_bank *banks;
    uint32_t bank_count, slots_per_bank;
    uint32_t dropping, dropped; /* inside a multi-descriptor packet; packets dropped so far */
} mt_rx_ring;
typedef struct mt_rx_io {
    void *context;
    void (*barrier)(void *);
    int (*publish)(void *, uint32_t);
} mt_rx_io;
/* Fixed-size groups of slots, backed by independent coherent allocations.
 * Every slot stays inside one bank. Validates all banks before writing any
 * descriptor; banks must also be virtually and DMA-address disjoint. */
MT_API int mt_rx_init(mt_rx_ring *, mt_desc *, const mt_rx_bank *,
    uint32_t bank_count, uint32_t slots_per_bank, uint32_t count,
    uint32_t stride, uint32_t capacity);
/* Initial hardware CPU index is head (the first unposted descriptor).
 * Receive copies the packet before giving a different spare slot to DMA. Buffers must be disjoint. */
MT_API int mt_rx_receive(mt_rx_ring *, uint8_t *, uint32_t,
                         uint32_t *, const mt_rx_io *);
#endif
