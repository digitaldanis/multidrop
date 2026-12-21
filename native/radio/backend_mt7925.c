/* SPDX-License-Identifier: GPL-3.0-or-later */
/* MT7925 behind the backend interface; the chip itself is in ../mt7925. */
#include "backend.h"

#include <stdatomic.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "log.h"
#include "mt792x/mt792x.h" /* mt792x_crc32 */
#include "radio_link.h"
#include "radio_memory.h"
#include "radio_session.h"

#define LOST_AFTER_US 2000000u      /* a frame the chip never reported */
#define DRAIN_US 100000u            /* before a channel switch */
#define MASK_EVERY_US 250000u

static struct chip {
    struct mt_hal *hal;
    mt_radio_memory memory;
    mt_mcu_runtime runtime;
    mt_chip control;
    mt_radio_session session;
    uint64_t masked;
    uint8_t scratch[MT_CLC_SCRATCH > MT_DATA_RX_CAPACITY ? MT_CLC_SCRATCH : MT_DATA_RX_CAPACITY];
    struct {
        uint64_t since;
        uint32_t cookie;
        uint8_t waiting, unicast;
    } sent[MT_DATA_TX_TOKENS];
} *chip;
static char problem[160];

static int failed(const char *what, int error) {
    snprintf(problem, sizeof(problem), "%s (stage %u, error %d)", what,
             chip ? (unsigned)chip->session.stage : 0u, error);
    return RADIO_FAILED;
}

/* ---- the chip code's view of the machine ---- */

static int io_read(void *context, uint32_t offset, uint32_t *value) {
    struct mt_hal *hal = context;
    *value = hal->rr(hal->ctx, offset);
    return MT_OK;
}

static int io_write(void *context, uint32_t offset, uint32_t value) {
    struct mt_hal *hal = context;
    hal->wr(hal->ctx, offset, value);
    return MT_OK;
}

static void io_barrier(void *context) {
    (void)context;
    atomic_thread_fence(memory_order_seq_cst);
}

static uint64_t io_milliseconds(void *context) {
    struct mt_hal *hal = context;
    return hal->now_us(hal->ctx) / 1000u;
}

static void io_pause(void *context) {
    struct mt_hal *hal = context;
    hal->sleep_us(hal->ctx, 100);
}

/* ---- */

static size_t stop_list(struct stop_op *out, size_t max) {
    /* What mt_chip_stop() does, as far as it goes without looking at answers. */
    static const struct stop_op list[] = {
        {STOP_WRITE, 0xe0010u, 2},          /* the card is the driver's */
        {STOP_WRITE, 0xd4204u, 0},          /* no interrupts: chip, PCIe side, firmware */
        {STOP_WRITE, 0x10188u, 0},
        {STOP_WRITE, 0xd41f4u, 0},
        {STOP_CLEAR, 0xd4208u, 0x18208005u},/* DMA off; again, as nobody waits for it */
        {STOP_CLEAR, 0xd4208u, 0x18208005u},
        {STOP_CLEAR, 0xd4100u, 0x30u},      /* DMA engine reset */
        {STOP_SET, 0xd4100u, 0x30u},
        {STOP_CLEAR, 0xf0140u, 1},          /* reset of the whole Wi-Fi part */
        {STOP_WAIT_MS, 0, 50},
        {STOP_SET, 0xf0140u, 1},
        {STOP_WRITE, 0x10188u, 0xff},       /* as the maker's driver expects it */
    };
    size_t n = sizeof(list) / sizeof(list[0]);
    if (n > max) return 0;
    memcpy(out, list, sizeof(list));
    return n;
}

/* Nobody answers the card's interrupts, and one that is on would keep
 * interrupting. The firmware may turn them on again. */
static void mask_interrupts(void) {
    static const uint32_t masks[] = {0xd4204u, 0x10188u};
    struct mt_hal *hal = chip->hal;
    uint64_t now = hal->now_us(hal->ctx);
    if (chip->masked && now - chip->masked < MASK_EVERY_US) return;
    chip->masked = now;
    for (int i = 0; i < 2; i++) {
        uint32_t v = hal->rr(hal->ctx, masks[i]);
        if (v && v != 0xffffffffu) hal->wr(hal->ctx, masks[i], 0);
    }
}

/* The firmware brings the rules of most countries, not of all, and the same
 * ones for every type of card it has tables for. */
static int knows_country(const struct radio_setup *setup) {
    for (uint32_t type = 0; type < 4; type++)
        if (mt_regd_request(setup->ram, (uint32_t)setup->ram_len, type, (const uint8_t *)setup->country,
                            chip->scratch, sizeof(chip->scratch)) > 0)
            return 1;
    return 0;
}

static void put32(uint8_t *p, uint32_t v) {
    for (int i = 0; i < 4; i++) p[i] = (uint8_t)(v >> (8 * i));
}

static int start(const struct radio_setup *setup) {
    static const char *const stages[] = {"", "taking over the card", "loading its firmware", "asking what it can do",
        "reading its type", "reading the country's rules", "power limits", "country power table", "its MAC",
        "its sender", "channel list", "listening"};
    mt_pcie_io io = {setup->hal, io_read, io_write, io_barrier, io_milliseconds, io_pause, NULL};
    mt_radio_config config;
    size_t size = 16u + setup->patch_len + setup->ram_len;
    uint8_t *bundle;
    int error;

    free(chip);
    chip = calloc(1, sizeof(*chip));
    bundle = malloc(size);
    if (!chip || !bundle) {
        free(bundle);
        return failed("out of memory", 0);
    }
    chip->hal = setup->hal;
    put32(bundle, 0x3546574du);
    put32(bundle + 4, 1);
    put32(bundle + 8, (uint32_t)setup->patch_len);
    put32(bundle + 12, (uint32_t)setup->ram_len);
    memcpy(bundle + 16, setup->patch, setup->patch_len);
    memcpy(bundle + 16 + setup->patch_len, setup->ram, setup->ram_len);

    memset(&config, 0, sizeof(config));
    memcpy(config.alpha2, setup->country, 2);
    if (!knows_country(setup)) {
        log_line("the firmware has no rules for %s, using the world-wide ones", setup->country);
        memcpy(config.alpha2, "00", 2);
    }
    config.environment = 1; /* indoor: the stricter reading */
    config.primary = config.center = setup->channel;
    config.width = 20;
    config.cap_half_dbm = setup->max_half_dbm;
    error = mt_radio_memory_prepare(&chip->memory, setup->hal->dma_virt, setup->hal->dma_page_bus,
                                    setup->hal->dma_len / MT_PAGE_BYTES, &chip->runtime, &io);
    if (!error)
        error = mt_radio_start(&chip->session, &chip->control, &chip->runtime, bundle, (uint32_t)size, &config,
                               chip->scratch, sizeof(chip->scratch));
    free(bundle);
    if (error) {
        uint32_t stage = chip->session.stage;
        failed("the card did not start", error);
        log_line("bring-up stopped at: %s", stage < sizeof(stages) / sizeof(stages[0]) ? stages[stage] : "?");
        return RADIO_FAILED;
    }
    error = mt_radio_set_address(&chip->session, setup->mac);
    return error ? failed("the card did not take its address", error) : RADIO_OK;
}

static void stop(void) {
    if (!chip) return;
    if (chip->session.attempted) {
        int error = mt_radio_stop(&chip->session);
        if (error) log_line("shutdown: error %d; the driver stops the card", error);
        if (chip->runtime.data_rx.dropped)
            log_line("%u oversized packets dropped", chip->runtime.data_rx.dropped);
    }
    free(chip);
    chip = NULL;
}

static uint8_t old_rate(uint8_t mode, uint8_t code) {
    static const uint8_t cck[4] = {2, 4, 11, 22};
    static const uint8_t ofdm[8] = {96, 48, 24, 12, 108, 72, 36, 18};
    if (mode == 0) return cck[code & 3u];
    return mode == 1 && code >= 8 && code <= 15 ? ofdm[code - 8] : 0;
}

static int receive(struct radio_frame *out) {
    mt_rx_frame f;
    uint32_t taken;
    mask_interrupts();
    for (;;) {
        int error = mt_radio_receive_frame(&chip->session, chip->scratch, sizeof(chip->scratch), &f, &taken);
        if (error == MT_PENDING && taken) continue;
        if (error == MT_PENDING) return RADIO_NOTHING;
        if (error) return failed("receiving", error);
        break;
    }
    memset(out, 0, sizeof(*out));
    out->data = f.data;
    out->len = f.size;
    /* The chip checked the FCS. Whether it also leaves it on the frame depends
     * on its firmware, so look: four bytes that are the CRC of the rest are it. */
    if (f.size > 28) {
        const uint8_t *tail = f.data + f.size - 4;
        uint32_t crc = (uint32_t)tail[0] | (uint32_t)tail[1] << 8 | (uint32_t)tail[2] << 16 | (uint32_t)tail[3] << 24;
        if (crc == mt792x_crc32(f.data, f.size - 4)) out->len -= 4;
    }
    out->time_us = chip->hal->now_us(chip->hal->ctx);
    out->channel = f.channel;
    out->has_signal = f.has_signal;
    out->signal_dbm = f.signal_dbm;
    out->rate_500k = old_rate(f.mode, f.rate);
    out->has_mcs = f.mode == 2 || f.mode == 3;
    out->mcs = f.rate;
    out->wide = f.bandwidth == 1;
    return RADIO_ONE;
}

/* The chip's table of fixed rates, 6 to 54 Mb/s. The 802.11b rates are not in
 * it; AWDL does not use them. */
static uint32_t rate_index(uint8_t rate_500k) {
    static const uint8_t rates[8] = {12, 18, 24, 36, 48, 72, 96, 108};
    for (uint32_t i = 0; i < 8; i++)
        if (rates[i] >= rate_500k) return 18u + i;
    return 25u;
}

static int transmit(const uint8_t *frame, uint32_t len, uint8_t rate_500k, uint32_t cookie) {
    uint32_t token = 0;
    int unicast = !(frame[4] & 1u);
    int error = mt_radio_transmit(&chip->session, frame, len, rate_index(rate_500k ? rate_500k : 24), !unicast, &token);
    if (error == MT_FULL) {
        for (uint32_t i = 0; i < MT_DATA_TX_TOKENS; i++)
            if (chip->sent[i].waiting) return RADIO_BUSY;
        return failed("the card no longer reports what it sent", error);
    }
    if (error == MT_INVALID && chip->session.ready) {
        failed("frame refused", error);
        return RADIO_REFUSED;
    }
    if (error || token >= MT_DATA_TX_TOKENS) return failed("sending", error);
    chip->sent[token].since = chip->hal->now_us(chip->hal->ctx);
    chip->sent[token].cookie = cookie;
    chip->sent[token].unicast = (uint8_t)unicast;
    chip->sent[token].waiting = 1;
    return RADIO_OK;
}

static int done(struct radio_done *out) {
    uint64_t now = chip->hal->now_us(chip->hal->ctx);
    mt_tx_done d;
    if (!chip->session.ready) return failed("sending", chip->session.error);
    while (mt_raw_tx_take_done(&chip->memory.queue, &d)) {
        if (d.token >= MT_DATA_TX_TOKENS || !chip->sent[d.token].waiting) continue; /* already given up on */
        chip->sent[d.token].waiting = 0;
        out->cookie = chip->sent[d.token].cookie;
        out->result = RL_TXR_DONE;
        out->acked = !chip->sent[d.token].unicast ? RL_ACK_NOT_REQUESTED : d.acked ? RL_ACK_YES : RL_ACK_NO;
        out->attempts = (uint8_t)d.attempts;
        out->elapsed_us = (uint32_t)(now - chip->sent[d.token].since);
        return RADIO_ONE;
    }
    for (uint32_t i = 0; i < MT_DATA_TX_TOKENS; i++) {
        if (!chip->sent[i].waiting || now - chip->sent[i].since < LOST_AFTER_US) continue;
        /* The page stays with the chip, only the sender hears that it is gone. */
        chip->sent[i].waiting = 0;
        out->cookie = chip->sent[i].cookie;
        out->result = RL_TXR_LOST;
        out->acked = RL_ACK_UNKNOWN;
        out->attempts = 0;
        out->elapsed_us = (uint32_t)(now - chip->sent[i].since);
        return RADIO_ONE;
    }
    return RADIO_NOTHING;
}

static int set_channel(uint8_t channel) {
    uint64_t end = chip->hal->now_us(chip->hal->ctx) + DRAIN_US;
    int error;
    /* The chip takes the command only with nothing left to send. */
    while ((error = mt_radio_channel(&chip->session, channel, channel, 20)) == MT_PENDING) {
        uint32_t n;
        if (chip->hal->now_us(chip->hal->ctx) >= end) break;
        error = mt_radio_service(&chip->session, 16, &n);
        if (error && error != MT_PENDING) break;
        io_pause(chip->hal);
    }
    if (!error) return RADIO_OK;
    failed(error == MT_PENDING ? "still sending on the old channel" : "changing the channel", error);
    return chip->session.ready ? RADIO_REFUSED : RADIO_FAILED;
}

static uint8_t current_channel(void) { return chip ? (uint8_t)chip->session.channel.primary : 0; }

/* The firmware knows each country's rules, but tells only once it runs.
 * Channels that need radar detection are out in any case. */
static int may_send(uint8_t channel) {
    if (chip && chip->session.ready && channel == chip->session.channel.primary &&
        !mt_channel_permits_tx(&chip->session.channel))
        return 0;
    return (channel >= 1 && channel <= 13) || (channel >= 36 && channel <= 48 && channel % 4 == 0) ||
           (channel >= 149 && channel <= 165 && channel % 4 == 1);
}

static const char *last_error(void) { return problem; }

const struct radio_backend backend_mt7925 = {
    "mt7925", MT_MEMORY_PAGES, 0x200000u, MT_TX_PAYLOAD_MAX, stop_list, start, stop,
    receive, transmit, done, set_channel, current_channel, may_send, last_error};
