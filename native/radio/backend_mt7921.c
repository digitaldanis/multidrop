/* SPDX-License-Identifier: GPL-3.0-or-later */
/* MT7921 behind the backend interface; the chip itself is in ../mt7921. */
#include "backend.h"

#include <stdio.h>
#include <string.h>

#include "log.h"
#include "mt792x/mt792x.h"
#include "radio_link.h"

#define SLOTS 64u

static struct mt792x chip;
static char problem[160];
static struct {
    uint32_t theirs, ours;
    uint8_t used;
} cookies[SLOTS];

static int failed(const char *what, int error) {
    snprintf(problem, sizeof(problem), "%s: %s (%d)", what, mt792x_strerror(error), error);
    return RADIO_FAILED;
}

static size_t stop_list(struct stop_op *out, size_t max) {
    struct mt792x_stop_op ops[MT792X_STOP_OPS_COUNT];
    size_t n = mt792x_stop_ops(ops, MT792X_STOP_OPS_COUNT);
    if (n > max) return 0;
    for (size_t i = 0; i < n; i++) {
        out[i].kind = ops[i].kind; /* same numbers */
        out[i].offset = ops[i].bar_offset;
        out[i].value = ops[i].value;
    }
    return n;
}

static int start(const struct radio_setup *setup) {
    struct mt792x_fw fw = {setup->patch, setup->patch_len, setup->ram, setup->ram_len};
    struct mt792x_sniffer_cfg cfg;
    int error;

    memset(cookies, 0, sizeof(cookies));
    error = mt792x_init(&chip, setup->hal);
    if (error) return failed("memory", error);
    /* Without a station entry the chip's normal data queues hold a frame for
     * up to half a second and pick 1 Mb/s. The management queue at a fixed
     * rate sends it within milliseconds. */
    chip.opt.tx_data_altx = 1;
    chip.opt.tx_data_fixed_rate = 1;
    chip.opt.tx_power_max_half_db = setup->max_half_dbm;
    error = mt792x_bringup(&chip, &fw, MT792X_STAGE_POSTBOOT);
    if (error) {
        failed("the card did not start", error);
        log_line("bring-up stopped at step %d", mt792x_failed_step(&chip));
        return RADIO_FAILED;
    }
    memset(&cfg, 0, sizeof(cfg));
    cfg.channel = setup->channel;
    cfg.band = channel_band(setup->channel) ? MT792X_BAND_5GHZ : MT792X_BAND_2GHZ;
    cfg.flags = MT792X_SNIFF_CONTROL | MT792X_SNIFF_OTHER_BSS;
    cfg.allow_tx = 1;
    cfg.mac = setup->mac;
    error = mt792x_sniffer_start(&chip, &cfg);
    return error ? failed("the card did not start to listen", error) : RADIO_OK;
}

static void stop(void) {
    if (!chip.hal) return;
    mt792x_shutdown(&chip);
    if (chip.shutdown_error) log_line("shutdown: %s", mt792x_strerror(chip.shutdown_error));
    memset(&chip, 0, sizeof(chip));
}

/* Chip rate code -> 500 kb/s. */
static uint8_t old_rate(uint8_t mode, uint8_t code) {
    static const uint8_t cck[4] = {2, 4, 11, 22};
    static const uint8_t ofdm[8] = {96, 48, 24, 12, 108, 72, 36, 18};
    if (mode == 0) return cck[code & 3u];
    return mode == 1 && code >= 8 && code <= 15 ? ofdm[code - 8] : 0;
}

static int receive(struct radio_frame *out) {
    struct mt792x_rx_frame f;
    int r;
    while ((r = mt792x_rx_poll(&chip, &f)) == 1) {
        if (!f.fcs_ok || (f.flags & MT792X_RXF_HDR_TRANS)) continue;
        memset(out, 0, sizeof(*out));
        out->data = f.data;
        out->len = f.len;
        out->time_us = f.host_time_us;
        out->channel = f.channel;
        out->has_signal = f.rssi_dbm != -128;
        out->signal_dbm = f.rssi_dbm;
        if (f.flags & MT792X_RXF_RATE) {
            out->rate_500k = old_rate(f.rate_mode, f.rate_idx);
            out->has_mcs = f.rate_mode == 2 || f.rate_mode == 3;
            out->mcs = f.rate_idx;
            out->wide = f.rate_bw == 1;
        }
        return RADIO_ONE;
    }
    return r < 0 ? failed("receiving", r) : RADIO_NOTHING;
}

static uint8_t rate_code(uint8_t rate_500k) {
    static const struct { uint8_t rate, code, cck; } rates[] = {
        {2, MT792X_RATE_CCK_1M, 1},    {4, MT792X_RATE_CCK_2M, 1},    {11, MT792X_RATE_CCK_5_5M, 1},
        {22, MT792X_RATE_CCK_11M, 1},  {12, MT792X_RATE_OFDM_6M, 0},  {18, MT792X_RATE_OFDM_9M, 0},
        {24, MT792X_RATE_OFDM_12M, 0}, {36, MT792X_RATE_OFDM_18M, 0}, {48, MT792X_RATE_OFDM_24M, 0},
        {72, MT792X_RATE_OFDM_36M, 0}, {96, MT792X_RATE_OFDM_48M, 0}, {108, MT792X_RATE_OFDM_54M, 0}};
    for (size_t i = 0; i < sizeof(rates) / sizeof(rates[0]); i++)
        if (rates[i].rate == rate_500k)
            return rates[i].cck && chip.cur_band != MT792X_BAND_2GHZ ? MT792X_RATE_OFDM_6M : rates[i].code;
    return MT792X_RATE_OFDM_12M;
}

static int transmit(const uint8_t *frame, uint32_t len, uint8_t rate_500k, uint32_t cookie) {
    struct mt792x_tx_req request;
    unsigned slot = 0;
    int error;
    while (slot < SLOTS && cookies[slot].used) slot++;
    if (slot == SLOTS) return RADIO_BUSY;
    memset(&request, 0, sizeof(request));
    request.frame = frame;
    request.len = len;
    request.rate = rate_code(rate_500k);
    request.want_ack = request.want_status = !(frame[4] & 1u);
    error = mt792x_tx_frame(&chip, &request, &cookies[slot].theirs);
    if (error == MT792X_E_TX_BUSY) return RADIO_BUSY;
    if (error == MT792X_E_TX_FRAME || error == MT792X_E_TX_DENIED || error == MT792X_E_INVAL) {
        failed("frame refused", error);
        return RADIO_REFUSED;
    }
    if (error) return failed("sending", error);
    cookies[slot].ours = cookie;
    cookies[slot].used = 1;
    return RADIO_OK;
}

static int done(struct radio_done *out) {
    static const uint8_t acks[] = {RL_ACK_UNKNOWN, RL_ACK_YES, RL_ACK_NO, RL_ACK_NOT_REQUESTED};
    struct mt792x_tx_done d;
    int r;
    while ((r = mt792x_tx_done_get(&chip, &d)) == 1)
        for (unsigned i = 0; i < SLOTS; i++) {
            if (!cookies[i].used || cookies[i].theirs != d.cookie) continue;
            cookies[i].used = 0;
            out->cookie = cookies[i].ours;
            out->result = d.result == MT792X_TXR_DONE ? RL_TXR_DONE
                        : d.result == MT792X_TXR_LOST ? RL_TXR_LOST : RL_TXR_ABORTED;
            out->acked = d.acked < sizeof(acks) ? acks[d.acked] : RL_ACK_UNKNOWN;
            out->attempts = d.tx_count;
            out->elapsed_us = d.elapsed_us;
            return RADIO_ONE;
        }
    return r < 0 ? failed("sending", r) : RADIO_NOTHING;
}

static int set_channel(uint8_t channel) {
    int error = mt792x_sniffer_set_channel(&chip, channel,
        channel_band(channel) ? MT792X_BAND_5GHZ : MT792X_BAND_2GHZ, NULL);
    if (!error) return RADIO_OK;
    failed("changing the channel", error);
    return chip.bus_dead ? RADIO_FAILED : RADIO_REFUSED;
}

/* No radar detection here, and only one set of power limits (Europe's), so
 * only what is allowed about everywhere. */
static int may_send(uint8_t channel) {
    return (channel >= 1 && channel <= 13) || (channel >= 36 && channel <= 48 && channel % 4 == 0);
}

static uint8_t current_channel(void) { return chip.cur_channel; }
static const char *last_error(void) { return problem; }

const struct radio_backend backend_mt7921 = {
    "mt7921", 512, 0x100000u, MT792X_TX_MAX_FRAME, stop_list, start, stop,
    receive, transmit, done, set_channel, current_channel, may_send, last_error};
