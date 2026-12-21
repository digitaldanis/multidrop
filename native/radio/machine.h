/* SPDX-License-Identifier: GPL-3.0-or-later */
/* The way to the card from an ordinary program: its registers, and memory it
 * may read and write. On Windows through our driver (../driver); on Linux
 * through VFIO, which is only used to try the chip code on real hardware. */
#ifndef MULTIDROP_MACHINE_H
#define MULTIDROP_MACHINE_H

#include "backend.h"

struct machine;

/* Only the memory: `pages` locked 4 KiB pages below 4 GiB. No card needed. */
struct machine *machine_open(uint32_t pages, char *error, size_t error_len);
/* The card. The stop list is in place before anything can start DMA. `where`
 * is the PCI address for VFIO, unused on Windows. */
int machine_attach(struct machine *, const char *where, uint32_t bar_bytes, const struct stop_op *, size_t count,
                   char *error, size_t error_len);
struct mt_hal *machine_hal(struct machine *);
/* Lets go of the card first, which replays the stop list, and only then of
 * the memory. */
void machine_close(struct machine *);

#endif
