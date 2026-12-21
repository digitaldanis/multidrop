/* SPDX-License-Identifier: BSD-3-Clause-Clear */
#ifndef MT7925_RAW_RX_H
#define MT7925_RAW_RX_H
#include "rx_ring.h"
/* Diagnostic outcomes, counted only for consumed RX packets. Counters saturate;
 * U2M means RXD3 ADDR_TYPE==1, not proof of an authenticated peer. */
enum mt_rx_outcome { MT_RX_ACCEPT, MT_RX_OTHER, MT_RX_AIR_ERROR,
    MT_RX_TRANSLATED, MT_RX_CIPHER, MT_RX_PROTECTED, MT_RX_CONTROL,
    MT_RX_MALFORMED, MT_RX_OUTCOMES };
typedef struct mt_rx_stats {
    uint32_t outcomes[MT_RX_OUTCOMES], to_local[MT_RX_OUTCOMES];
    uint32_t local_error_bits[6], first_local_error[8]; /* RXD only, no payload. */
    /* Bounded evidence from rejected raw U2M/HDR_TRANS_ERROR packets with no
     * RXD FCS error. Not an ACK assertion and never delivered to AWDL. Keep the
     * first complete FC/Duration/RA prefix; count later candidates/malformed
     * layouts without replacing it. frame_bytes excludes configured FCS. */
    uint32_t short_candidates, short_malformed, short_offset, short_frame_bytes;
    uint32_t short_rxd[3], short_header_bytes; /* RXD1/2/3 belong to this sample. */
    uint8_t short_header[16];
} mt_rx_stats;
/* One raw 802.11 frame. data points into the packet it came from. */
typedef struct mt_rx_frame {
    const uint8_t *data;
    uint32_t size;      /* without FCS if fcs_present was right */
    uint8_t channel;    /* where it was received */
    uint8_t has_signal; /* the two below are only valid then */
    int8_t signal_dbm;  /* the better of the two antennas */
    uint8_t mode;       /* 0 CCK, 1 OFDM, 2 HT, 3 HT greenfield, 4 VHT, 8.. HE */
    uint8_t rate;       /* CCK/OFDM: the chip's rate code; HT: MCS index */
    uint8_t bandwidth;  /* 0 = 20 MHz, 1 = 40, 2 = 80 */
} mt_rx_frame;
/* Decodes one completed MT7925 RXD packet; may move its header two bytes to
 * close the A-MSDU padding. fcs_present is the configured RX policy, never
 * inferred from data. Non-frame events, translated/encrypted frames and
 * corrupt air frames are dropped (MT_PENDING); malformed/truncated descriptors
 * return MT_INVALID. No MMIO, no allocation. stats may be NULL. */
MT_API int mt_rx_decode(uint8_t *, uint32_t, uint32_t fcs_present,
    mt_rx_frame *, mt_rx_stats *);
#endif
