/* SPDX-License-Identifier: MIT */
/* What the driver and its one client agree on. Based on winawdl's
 * regproxy_ioctl.h, Copyright (c) 2026 Raphael Richaud, MIT; see multidrop_card.c. */
#pragma once
#include <initguid.h>

/* {dea09a59-70dd-410c-9480-29b0cdb5df30} */
DEFINE_GUID(GUID_DEVINTERFACE_MULTIDROP_CARD, 0xdea09a59, 0x70dd, 0x410c,
            0x94, 0x80, 0x29, 0xb0, 0xcd, 0xb5, 0xdf, 0x30);

#define CARD_DRIVER_VERSION 1u
#define CARD_MAX_DELAY_MS 100u
#define CARD_MAX_OPS 4096u
#define CARD_MAX_CLOSE_OPS 32u

#define IOCTL_CARD_INFO                                              \
  CTL_CODE(FILE_DEVICE_UNKNOWN, 0x800, METHOD_BUFFERED, FILE_ANY_ACCESS)
#define IOCTL_CARD_BATCH                                                   \
  CTL_CODE(FILE_DEVICE_UNKNOWN, 0x801, METHOD_BUFFERED, FILE_ANY_ACCESS)
/* Stores register writes the driver replays when the handle closes, so DMA a
 * client enabled is stopped however it dies. An empty input clears the list. */
#define IOCTL_CARD_SET_CLOSE_OPS                                           \
  CTL_CODE(FILE_DEVICE_UNKNOWN, 0x802, METHOD_BUFFERED, FILE_ANY_ACCESS)

enum {
  CARD_READ = 0,
  CARD_WRITE = 1,
  CARD_SET_BITS = 2,   /* register |= value */
  CARD_CLEAR_BITS = 3, /* register &= ~value */
  CARD_DELAY = 4,      /* no register access: wait `value` milliseconds (at most
                            * CARD_MAX_DELAY_MS). For reset pulses in close ops. */
};

#pragma pack(push, 1)
typedef struct _CARD_INFO {
  unsigned int version;
  unsigned int bar_len;
  unsigned long long bar_phys; /* translated, as the CPU sees it */
  unsigned int direct_mapped;  /* 1 = host maps the BAR, 0 = system calls */
} CARD_INFO;

/* Offsets must be naturally aligned for their width; clients split the rest. */
typedef struct _CARD_OP {
  unsigned int offset;
  unsigned int value;  /* in for writes and bit ops, out for reads */
  unsigned char width; /* 1, 2 or 4 */
  unsigned char kind;  /* CARD_READ and friends */
  unsigned short reserved;
} CARD_OP;
#pragma pack(pop)
