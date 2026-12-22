/* SPDX-License-Identifier: GPL-3.0-or-later */
/* The radio server: one client, the protocol in radio_link.h.
 *
 * Received frames go to the client with a radiotap header (only AWDL's, not
 * our own); its frames go out in order, with an answer for each; it can switch
 * the channel. The session ends when the client disconnects or stays silent
 * for RL_LEASE_MS, so a crash never leaves the card transmitting.
 *
 * A single thread polls the radio and the client. With nothing to do it waits
 * 100 us at a time, which on Windows keeps one core busy while AirDrop is on:
 * AWDL's schedule does not forgive the 1 to 15 ms of a sleeping thread.
 *
 * Based on radiod of mtdrop (GPL-3.0-or-later), see ../README.md. */
#include "serve.h"

#include <stdlib.h>
#include <string.h>

#include "log.h"
#include "radio_link.h"

#define OUT_SLOTS 512u
#define OUT_RX_LIMIT 448u           /* received frames leave room for answers */
#define WAIT_SLOTS 512u             /* frames the radio had no room for yet */
#define WAIT_MAX_US 500000u         /* by then TCP has sent it again anyway */
#define BURST 64u
#define STATUS_US 60000000u
#define CHANNEL_LINES 10u

struct message {
    uint32_t len;
    uint8_t bytes[RL_MAX_MESSAGE];
};
struct waiting {
    uint64_t since;
    uint32_t cookie, len;
    uint8_t rate;
    uint8_t frame[RL_MAX_PAYLOAD];
};
struct server {
    struct link *link;
    const struct radio_backend *radio;
    const struct serve_options *options;
    struct message *out;
    unsigned out_head, out_count;
    struct waiting *wait;
    unsigned wait_head, wait_count, wait_total, wait_deepest, wait_late;
    uint8_t mac[6], filter[6];
    int filtering;
    unsigned channel_lines;
    uint64_t started;
    struct rl_stats stats;
    uint8_t bye;                    /* enum rl_bye_reason */
};

static void count(struct server *s, enum rl_stat what) { s->stats.v[what]++; }

static int queue(struct server *s, uint16_t type, const uint8_t *a, size_t alen, const uint8_t *b, size_t blen) {
    struct message *m;
    if (s->out_count >= (type == RL_RX ? OUT_RX_LIMIT : OUT_SLOTS) || alen + blen > RL_MAX_PAYLOAD) return -1;
    m = &s->out[(s->out_head + s->out_count++) % OUT_SLOTS];
    rl_put_header(m->bytes, RL_HEADER_SIZE, type, (uint32_t)(alen + blen));
    memcpy(m->bytes + RL_HEADER_SIZE, a, alen);
    if (blen) memcpy(m->bytes + RL_HEADER_SIZE + alen, b, blen);
    m->len = (uint32_t)(RL_HEADER_SIZE + alen + blen);
    return 0;
}

static int send_queued(struct server *s) {
    while (s->out_count) {
        int r = link_send(s->link, s->out[s->out_head].bytes, s->out[s->out_head].len);
        if (r != LINK_ONE) return r;
        s->out_head = (s->out_head + 1u) % OUT_SLOTS;
        s->out_count--;
    }
    return LINK_ONE;
}

static void answer(struct server *s, const struct radio_done *d, int32_t error) {
    struct rl_tx_status status = {d->cookie, d->result, d->acked, d->attempts, s->radio->channel(), d->elapsed_us, error};
    uint8_t p[RL_TX_STATUS_SIZE];
    rl_put_tx_status(p, sizeof(p), &status);
    (void)queue(s, RL_TX_STATUS, p, sizeof(p), NULL, 0);
}

static void refuse(struct server *s, uint32_t cookie, int32_t error) {
    struct radio_done d = {cookie, RL_TXR_REFUSED, RL_ACK_UNKNOWN, 0, 0};
    count(s, RL_ST_TX_REFUSED);
    answer(s, &d, error);
}

/* ---- from the air to the client ---- */

static int take_frames(struct server *s) {
    struct radio_frame f;
    int n = 0, r = RADIO_NOTHING;
    while (n < (int)BURST && (r = s->radio->receive(&f)) == RADIO_ONE) {
        struct rl_rx_meta meta;
        uint8_t radiotap[RL_RADIOTAP_MAX];
        size_t len;
        n++;
        count(s, RL_ST_RX_FRAMES);
        if (f.len < 24 || (s->filtering && memcmp(f.data + 16, s->filter, 6) != 0)) {
            count(s, RL_ST_RX_FILTERED);
            continue;
        }
        if (memcmp(f.data + 10, s->mac, 6) == 0) {
            count(s, RL_ST_RX_OWN);
            continue;
        }
        memset(&meta, 0, sizeof(meta));
        meta.tsft_us = f.time_us;
        meta.channel = f.channel;
        meta.band = channel_band(f.channel);
        meta.has_signal = f.has_signal;
        meta.signal_dbm = f.signal_dbm;
        meta.rate_500k = f.rate_500k;
        meta.has_mcs = f.has_mcs;
        meta.mcs_index = f.mcs;
        meta.mcs_bw40 = f.wide;
        len = rl_radiotap_build(radiotap, sizeof(radiotap), &meta);
        if (!len || len + f.len > RL_MAX_PAYLOAD) count(s, RL_ST_RX_FILTERED);
        else count(s, queue(s, RL_RX, radiotap, len, f.data, f.len) ? RL_ST_RX_PIPE_FULL : RL_ST_RX_FORWARDED);
    }
    return n < (int)BURST && r != RADIO_NOTHING ? r : n;
}

/* ---- from the client to the air ---- */

static int is_unicast_data(const uint8_t *frame) { return ((frame[0] >> 2) & 3u) == 2u && !(frame[4] & 1u); }

/* RADIO_OK also stands for "refused, and the client knows". */
static int submit(struct server *s, uint32_t cookie, const uint8_t *frame, uint32_t len, uint8_t rate) {
    int r = s->radio->transmit(frame, len, rate, cookie);
    if (r == RADIO_OK) count(s, RL_ST_TX_SUBMITTED);
    else if (r == RADIO_REFUSED) {
        refuse(s, cookie, r);
        r = RADIO_OK;
    }
    return r;
}

/* Frames leave in the order they came, so a new one waits behind the others. */
static int send_waiting(struct server *s) {
    int n = 0;
    while (s->wait_count) {
        struct waiting *w = &s->wait[s->wait_head];
        if (clock_us() - w->since > WAIT_MAX_US) {
            s->wait_late++;
            refuse(s, w->cookie, RADIO_BUSY);
        } else {
            int r = submit(s, w->cookie, w->frame, w->len, w->rate);
            if (r == RADIO_BUSY) break;
            if (r != RADIO_OK) return r;
        }
        s->wait_head = (s->wait_head + 1u) % WAIT_SLOTS;
        s->wait_count--;
        n++;
    }
    return n;
}

static int on_transmit(struct server *s, const uint8_t *payload, size_t size) {
    const uint8_t *frame = NULL;
    size_t len = 0;
    uint32_t cookie = 0;
    uint8_t rate = 0;
    struct waiting *w;
    int r;

    /* The sender's address is always ours: the card acknowledges nothing else. */
    if (rl_parse_tx(payload, size, &cookie, &frame, &len, &rate) != 0 || len > s->radio->max_frame ||
        memcmp(frame + 10, s->mac, 6) != 0 || !s->radio->may_send(s->radio->channel())) {
        refuse(s, cookie, RADIO_REFUSED);
        return RADIO_OK;
    }
    if (s->options->data_rate_500k && is_unicast_data(frame)) rate = s->options->data_rate_500k;
    r = send_waiting(s);
    if (r < 0) return r;
    if (!s->wait_count) {
        r = submit(s, cookie, frame, (uint32_t)len, rate);
        if (r != RADIO_BUSY) return r;
    }
    if (s->wait_count == WAIT_SLOTS) {
        refuse(s, cookie, RADIO_BUSY);
        return RADIO_OK;
    }
    w = &s->wait[(s->wait_head + s->wait_count++) % WAIT_SLOTS];
    w->since = clock_us();
    w->cookie = cookie;
    w->len = (uint32_t)len;
    w->rate = rate;
    memcpy(w->frame, frame, len);
    s->wait_total++;
    if (s->wait_count > s->wait_deepest) s->wait_deepest = s->wait_count;
    return RADIO_OK;
}

static int take_answers(struct server *s) {
    struct radio_done d;
    int n = 0, r;
    while ((r = s->radio->done(&d)) == RADIO_ONE) {
        n++;
        if (d.result == RL_TXR_DONE) count(s, RL_ST_TX_DONE);
        if (d.result == RL_TXR_LOST) count(s, RL_ST_TX_LOST);
        if (d.acked == RL_ACK_YES) count(s, RL_ST_TX_ACKED);
        if (d.acked == RL_ACK_NO) count(s, RL_ST_TX_NOT_ACKED);
        answer(s, &d, 0);
    }
    return r < 0 ? r : n;
}

static int on_channel(struct server *s, uint8_t channel) {
    uint64_t before = clock_us();
    int r = s->radio->set_channel(channel);
    struct rl_channel c = {s->radio->channel(), r == RADIO_OK, 0, 0, (uint32_t)(clock_us() - before)};
    uint8_t p[RL_CHANNEL_SIZE];
    c.tx_allowed = (uint8_t)s->radio->may_send(c.channel);
    count(s, r == RADIO_OK ? RL_ST_CHANNEL_SWITCHES : RL_ST_CHANNEL_FAILURES);
    if (r != RADIO_OK) log_line("channel %u: %s", channel, s->radio->error());
    else if (s->channel_lines < CHANNEL_LINES) {
        s->channel_lines++;
        log_line("channel %u after %u us%s", channel, c.elapsed_us,
                 s->channel_lines == CHANNEL_LINES ? " (further ones are not logged)" : "");
    }
    rl_put_channel(p, sizeof(p), &c);
    (void)queue(s, RL_CHANNEL, p, sizeof(p), NULL, 0);
    return r == RADIO_FAILED ? r : RADIO_OK;
}

/* RADIO_OK, RADIO_FAILED, or RADIO_REFUSED for a message that makes no sense. */
static int on_message(struct server *s, const uint8_t *message, size_t size) {
    static const uint8_t none[6];
    const uint8_t *p = message + RL_HEADER_SIZE;
    struct rl_header h;
    uint8_t stats[RL_STATS_SIZE];
    if (rl_get_header(message, size, &h) != 0) return RADIO_REFUSED;
    count(s, RL_ST_MESSAGES_IN);
    switch (h.type) {
    case RL_TX:
        return on_transmit(s, p, h.length);
    case RL_SET_CHANNEL:
        return h.length == 1 ? on_channel(s, p[0]) : RADIO_REFUSED;
    case RL_SET_BSSID_FILTER:
        if (h.length != 6) return RADIO_REFUSED;
        memcpy(s->filter, p, 6);
        s->filtering = memcmp(p, none, 6) != 0;
        return RADIO_OK;
    case RL_HEARTBEAT:
        return h.length == 0 ? RADIO_OK : RADIO_REFUSED;
    case RL_STATS_REQ:
        if (h.length != 0) return RADIO_REFUSED;
        s->stats.v[RL_ST_UPTIME_MS] = (uint32_t)((clock_us() - s->started) / 1000u);
        rl_put_stats(stats, sizeof(stats), &s->stats);
        (void)queue(s, RL_STATS, stats, sizeof(stats), NULL, 0);
        return RADIO_OK;
    default:
        return RADIO_REFUSED;
    }
}

/* ---- */

static void summary(const struct server *s, const char *what) {
    const uint32_t *v = s->stats.v;
    log_line("%s: %u s; received %u, for us %u, client too slow %u; sent %u, acknowledged %u, not %u, lost %u, "
             "refused %u; waited for room %u (deepest %u, too late %u)", what,
             (unsigned)((clock_us() - s->started) / 1000000u), v[RL_ST_RX_FRAMES], v[RL_ST_RX_FORWARDED],
             v[RL_ST_RX_PIPE_FULL], v[RL_ST_TX_SUBMITTED], v[RL_ST_TX_ACKED], v[RL_ST_TX_NOT_ACKED], v[RL_ST_TX_LOST],
             v[RL_ST_TX_REFUSED], s->wait_total, s->wait_deepest, s->wait_late);
}

static void hello(struct server *s) {
    uint8_t p[RL_HELLO_SIZE];
    struct rl_hello h;
    memset(&h, 0, sizeof(h));
    h.version = RL_VERSION;
    h.channel = s->radio->channel();
    h.band = channel_band(h.channel);
    h.width_mhz = 20;
    h.tx_allowed = (uint8_t)s->radio->may_send(h.channel);
    memcpy(h.addr, s->mac, 6);
    h.max_frame = s->radio->max_frame;
    h.lease_ms = RL_LEASE_MS;
    rl_put_hello(p, sizeof(p), &h);
    (void)queue(s, RL_HELLO, p, sizeof(p), NULL, 0);
}

/* Returns when the session is over; s->bye says why if the radio ends it. */
static void session(struct server *s, const volatile int *stop_requested) {
    uint8_t message[RL_MAX_MESSAGE];
    uint64_t heard = s->started, status = s->started + STATUS_US;
    uint64_t end = s->started + (uint64_t)s->options->max_seconds * 1000000u;
    for (;;) {
        uint64_t now = clock_us();
        size_t size = 0;
        int busy, r;
        if (now >= end || *stop_requested) {
            log_line(*stop_requested ? "asked to stop" : "time is up");
            s->bye = RL_BYE_TIME_LIMIT;
            return;
        }
        if (now - heard > RL_LEASE_MS * 1000ull) {
            log_line("nothing heard from the client for %u ms", RL_LEASE_MS);
            return;
        }
        r = link_receive(s->link, message, sizeof(message), &size);
        if (r == LINK_GONE) {
            log_line("the client is gone");
            return;
        }
        busy = r == LINK_ONE;
        if (busy) {
            heard = now;
            r = on_message(s, message, size);
        }
        if (r == RADIO_REFUSED || r == LINK_TOO_LONG) {
            log_line("the client sent something that is no message");
            s->bye = RL_BYE_PROTOCOL;
            return;
        }
        for (int step = 0; r >= 0 && step < 3; step++) {
            r = step == 0 ? take_frames(s) : step == 1 ? take_answers(s) : send_waiting(s);
            busy |= r > 0;
        }
        if (r < 0) {
            log_line("the radio failed: %s", s->radio->error());
            s->bye = RL_BYE_RADIO_ERROR;
            return;
        }
        if (send_queued(s) == LINK_GONE) {
            log_line("the client is gone");
            return;
        }
        if (now >= status) {
            summary(s, "so far");
            status += STATUS_US;
        }
        if (!busy) wait_us(100);
    }
}

int serve(struct link *link, const struct radio_backend *radio, const uint8_t mac[6],
          const struct serve_options *options, const volatile int *stop_requested) {
    static const uint8_t awdl[6] = {0x00, 0x25, 0x00, 0xff, 0x94, 0x73};
    struct server *s = calloc(1, sizeof(*s));
    uint64_t end = clock_us() + (uint64_t)options->wait_seconds * 1000000u;
    int r = LINK_NONE, code = 1;

    if (s) {
        s->out = malloc(OUT_SLOTS * sizeof(*s->out));
        s->wait = malloc(WAIT_SLOTS * sizeof(*s->wait));
    }
    if (!s || !s->out || !s->wait) {
        log_line("out of memory");
        goto out;
    }
    s->link = link;
    s->radio = radio;
    s->options = options;
    memcpy(s->mac, mac, 6);
    memcpy(s->filter, awdl, 6);
    s->filtering = !options->everything;

    while (r == LINK_NONE && clock_us() < end && !*stop_requested) r = link_wait(link, 200);
    if (r != LINK_ONE) {
        log_line(r == LINK_NONE ? "no client came" : "the client could not connect");
        goto out;
    }
    s->started = clock_us();
    hello(s);
    log_line("client connected; at most %u s", options->max_seconds);
    session(s, stop_requested);
    if (s->bye) {
        uint8_t reason[4] = {s->bye, 0, 0, 0};
        uint64_t until = clock_us() + 200000u;
        (void)queue(s, RL_BYE, reason, sizeof(reason), NULL, 0);
        while (clock_us() < until && send_queued(s) != LINK_GONE && (s->out_count || link_idle(link) == LINK_NONE))
            wait_us(500);
    }
    summary(s, "session");
    code = s->bye == RL_BYE_RADIO_ERROR || s->bye == RL_BYE_PROTOCOL;
out:
    if (s) {
        free(s->out);
        free(s->wait);
    }
    free(s);
    return code;
}
