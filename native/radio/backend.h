/* SPDX-License-Identifier: GPL-3.0-or-later */
/* What the radio server needs from a Wi-Fi chip. One implementation per chip
 * family, plus one without any hardware for tests. There is one radio per
 * process; everything is called from the server's single thread and nothing
 * here blocks for longer than a channel switch. */
#ifndef MULTIDROP_BACKEND_H
#define MULTIDROP_BACKEND_H

#include <stddef.h>
#include <stdint.h>

#include "mt792x/hal.h"

/* A register operation the driver replays when our handle closes, however the
 * program ends: it takes the chip's DMA away from memory that is no longer ours. */
enum stop_kind { STOP_WRITE = 1, STOP_SET = 2, STOP_CLEAR = 3, STOP_WAIT_MS = 4 };
#define STOP_LIST_MAX 32u
struct stop_op {
    uint8_t kind;
    uint32_t offset, value;
};

struct radio_setup {
    struct mt_hal *hal;                 /* NULL for a backend without hardware */
    const uint8_t *patch, *ram;         /* firmware images */
    size_t patch_len, ram_len;
    uint8_t channel;
    uint8_t mac[6];                     /* the address to answer to and send from */
    char country[3];                    /* ISO 3166, "00" = unknown */
    uint8_t max_half_dbm;               /* never send stronger than this, in 0.5 dBm */
    const char *air;                    /* loopback only: "own port:other port" */
};

struct radio_frame {
    const uint8_t *data;                /* 802.11 without FCS, valid until the next receive() */
    uint32_t len;
    uint64_t time_us;
    uint8_t channel;
    uint8_t has_signal;
    int8_t signal_dbm;
    uint8_t rate_500k;                  /* 0 = not one of the old rates */
    uint8_t has_mcs, mcs, wide;         /* 802.11n: index, 40 MHz */
};

struct radio_done {
    uint32_t cookie;
    uint8_t result, acked;              /* enum rl_tx_result, enum rl_ack */
    uint8_t attempts;                   /* 0 = unknown */
    uint32_t elapsed_us;
};

enum { RADIO_OK = 0, RADIO_NOTHING = 0, RADIO_ONE = 1, RADIO_BUSY = -1, RADIO_REFUSED = -2, RADIO_FAILED = -3 };

struct radio_backend {
    const char *name;                   /* what --card calls it */
    uint32_t pages;                     /* DMA memory it needs, in 4 KiB pages */
    uint32_t bar_bytes;                 /* smallest register window */
    uint16_t max_frame;
    size_t (*stop_list)(struct stop_op *out, size_t max);

    /* Up and listening, or RADIO_FAILED. stop() is due either way. */
    int (*start)(const struct radio_setup *);
    void (*stop)(void);
    /* RADIO_ONE: a frame. RADIO_NOTHING. RADIO_FAILED: the radio is lost. */
    int (*receive)(struct radio_frame *);
    /* Copies the frame. RADIO_OK: `cookie` comes back in exactly one done().
     * RADIO_BUSY: no room right now. RADIO_REFUSED: this frame never. */
    int (*transmit)(const uint8_t *frame, uint32_t len, uint8_t rate_500k, uint32_t cookie);
    int (*done)(struct radio_done *);   /* like receive() */
    int (*set_channel)(uint8_t channel);/* on failure the old channel stays, or RADIO_FAILED */
    uint8_t (*channel)(void);
    int (*may_send)(uint8_t channel);   /* in principle; the chip's country rules come on top */
    const char *(*error)(void);         /* what went wrong last, for people */
};

extern const struct radio_backend backend_mt7921, backend_mt7925, backend_loopback;

static inline uint8_t channel_band(uint8_t channel) { return channel > 14; } /* 1 = 5 GHz */

#endif
