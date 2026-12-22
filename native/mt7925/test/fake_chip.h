/* SPDX-License-Identifier: BSD-3-Clause-Clear */
/* A pretend MT7925 behind the library's callbacks: registers, four DMA rings,
 * and a firmware that boots, answers commands and returns transmitted frames.
 * Its memory is scattered 4 KiB pages, and touching a bus address outside of
 * them, or across a page border, is counted as a fault. */
#ifndef FAKE_CHIP_H
#define FAKE_CHIP_H
#include "../radio_session.h"
#include "../radio_memory.h"

#define FAKE_SENT 512u

typedef struct fake_chip {
    uint32_t *regs;
    uint8_t *view;
    uint32_t bus[MT_MEMORY_PAGES];
    uint64_t now_us;
    uint32_t faults;           /* bad DMA: wrong page, page crossed, ring overrun */
    uint32_t commands[256], uni[256], scatter_bytes, scatter_max;
    uint32_t sem_taken, started;
    int tx_status;             /* what TX-free reports: 0 = ACKed, 1..3 = not */
    int hold_tx;               /* keep frames in the air until fake_release() */
    int mute;                  /* answer nothing any more */
    uint32_t held[FAKE_SENT], nheld;
    uint8_t sent[FAKE_SENT][4096];
    uint32_t sent_len[FAKE_SENT], nsent;
    uint32_t last_command_bytes, max_command_bytes;
    uint8_t own[6], channel;
    uint32_t events_as_fragments; /* deliver the next data packet over this many descriptors */
} fake_chip;

void fake_init(fake_chip *, unsigned seed);
void fake_free(fake_chip *);
void fake_io(fake_chip *, mt_pcie_io *);
/* A packet from the air: RXD with signal and rate, then the frame. */
void fake_air(fake_chip *, const uint8_t *frame, uint32_t size, uint8_t channel, uint8_t rcpi);
int fake_data(fake_chip *, const uint8_t *packet, uint32_t size);
int fake_event(fake_chip *, const uint8_t *packet, uint32_t size);
void fake_release(fake_chip *);
#endif
