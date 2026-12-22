/* SPDX-License-Identifier: BSD-3-Clause-Clear */
#include <stdlib.h>
#include <string.h>
#include "fake_chip.h"

#define REG(o) c->regs[(o) / 4u]
#define TX_DATA 0xd4300u
#define TX_CMD 0xd43f0u
#define TX_FWDL 0xd4400u
#define RX_EVENT 0xd4500u
#define RX_DATA 0xd4520u
#define FW_STATE 0xe00f0u

static uint32_t le16(const uint8_t *p) { return (uint32_t)p[0] | (uint32_t)p[1] << 8; }
static uint32_t le32(const uint8_t *p) { return le16(p) | le16(p + 2) << 16; }
static void put16(uint8_t *p, uint32_t v) { p[0] = (uint8_t)v; p[1] = (uint8_t)(v >> 8); }
static void put32(uint8_t *p, uint32_t v) { put16(p, v); put16(p + 2, v >> 16); }

/* The chip's own view of memory: only whole objects inside one known page. */
static uint8_t *dma(fake_chip *c, uint32_t address, uint32_t size) {
    uint32_t i, page = address & ~4095u, offset = address & 4095u;
    if (size && size <= 4096u - offset)
        for (i = 0; i < MT_MEMORY_PAGES; ++i)
            if (c->bus[i] == page) return c->view + i * 4096u + offset;
    c->faults++;
    return NULL;
}

static uint32_t *descriptor(fake_chip *c, uint32_t ring, uint32_t index) {
    return (uint32_t *)(void *)dma(c, REG(ring) + index * 16u, 16);
}

/* Writes one packet into a receive ring, over `parts` descriptors. */
static int deliver(fake_chip *c, uint32_t ring, const uint8_t *p, uint32_t size, uint32_t parts) {
    uint32_t i, at = 0, count = REG(ring + 4);
    if (!count || !(REG(0xd4208u) & 4u)) return -1;
    for (i = 0; i < parts; ++i) {
        uint32_t index = REG(ring + 12), part = i + 1 == parts ? size - at : size / parts, *d;
        uint8_t *to;
        if (index == REG(ring + 8)) return -1; /* no buffer posted */
        d = descriptor(c, ring, index);
        if (!d) return -1;
        if (d[1] & 0x80000000u) { c->faults++; return -1; }
        if (part > ((d[1] >> 16) & 0x3fffu)) { c->faults++; return -1; }
        to = dma(c, d[0], part);
        if (!to) return -1;
        memcpy(to, p + at, part);
        at += part;
        d[1] = 0x80000000u | (i + 1 == parts ? 0x40000000u : 0) | part << 16;
        REG(ring + 12) = (index + 1) % count;
    }
    return 0;
}
int fake_event(fake_chip *c, const uint8_t *p, uint32_t size) { return deliver(c, RX_EVENT, p, size, 1); }
int fake_data(fake_chip *c, const uint8_t *p, uint32_t size) {
    uint32_t parts = c->events_as_fragments ? c->events_as_fragments : 1;
    c->events_as_fragments = 0;
    return deliver(c, RX_DATA, p, size, parts);
}

/* RXD (32 bytes), event header (12), body. */
static void answer(fake_chip *c, uint8_t eid, uint8_t seq, const uint8_t *body, uint32_t n) {
    uint8_t p[4096];
    if (c->mute) return;
    memset(p, 0, 44);
    put32(p, 0x38000000u | (44 + n));
    put16(p + 32, 12 + n);
    put16(p + 34, 0x3800);
    p[36] = eid;
    p[37] = seq;
    memcpy(p + 44, body, n);
    fake_event(c, p, 44 + n);
}
static void ack(fake_chip *c, uint8_t seq, uint32_t command) {
    uint8_t b[8] = {0};
    b[0] = (uint8_t)command;
    answer(c, 1, seq, b, 8);
}

static void rule(uint8_t *p, uint32_t from, uint32_t to, uint32_t flags) {
    put32(p, from); put32(p + 4, to); put32(p + 8, 80); put32(p + 12, 20); put32(p + 16, flags);
}

static void uni(fake_chip *c, uint32_t id, uint8_t seq, const uint8_t *body, uint32_t n) {
    static const uint8_t mac[6] = {0x00, 0x0c, 0xe7, 0x11, 0x22, 0x33};
    uint8_t r[256];
    uint32_t tag = n >= 6 ? le16(body + 4) : 0;
    c->uni[id]++;
    memset(r, 0, sizeof(r));
    if (id == 0x0e && tag == 3) { /* capabilities: MAC, PHY, chip */
        put16(r, 3);
        put16(r + 4, 7); put16(r + 6, 10); memcpy(r + 8, mac, 6);
        put16(r + 14, 8); put16(r + 16, 17); r[21] = 2; r[22] = 2; r[28] = 3;
        put16(r + 31, 0x20); put16(r + 33, 12); put32(r + 35, 0x20);
        answer(c, 0x43, seq, r, 43);
        return;
    }
    if (id == 0x0e) return; /* chip config has no answer */
    if (id == 0x2d && tag == 1) { /* EFUSE block 0xa70 */
        put16(r + 4, 2); put16(r + 6, 76); put32(r + 12, 0xa70); put32(r + 16, 1);
        put32(r + 20, 16);
        answer(c, 0x2d, seq, r, 80);
        return;
    }
    if (id == 0x2c && tag == 6) { /* decoded regulatory rules */
        put16(r + 4, 0); put16(r + 6, 64); put32(r + 8, 2); r[12] = 2;
        rule(r + 28, 2402, 2482, 0);
        rule(r + 60, 5170, 5250, 0);
        answer(c, 0x2c, seq, r, 92);
        return;
    }
    if (id == 1 && n >= 16) memcpy(c->own, body + 10, 6);
    if (id == 0x24 && tag == 1) c->channel = body[12];
    ack(c, seq, id);
}

static void command(fake_chip *c, const uint8_t *p, uint32_t n) {
    uint8_t seq = p[39], b[16] = {0};
    c->last_command_bytes = n;
    if (n > c->max_command_bytes) c->max_command_bytes = n;
    if (p[37] != 0xa0 || (le32(p) & 0xffffu) != n || le16(p + 32) != n - 32) { c->faults++; return; }
    if (le16(p + 34) != 0x8000) { uni(c, le16(p + 34), seq, p + 48, n - 48); return; }
    c->commands[p[36]]++;
    switch (p[36]) {
    case 4: REG(FW_STATE) = 1; return; /* back to the boot ROM */
    case 0x10:
        /* the answer to this one starts right after the sequence number */
        memset(b, 0, sizeof(b));
        {
            uint8_t e[48] = {0};
            int get = le32(p + 64) == 1;
            put32(e, 0x38000000u | 48u); put16(e + 32, 16); put16(e + 34, 0x3800);
            e[36] = 1; e[37] = seq; e[40] = get ? 2 : 3;
            c->sem_taken = (uint32_t)get;
            if (!c->mute) fake_event(c, e, 48);
        }
        return;
    case 2: REG(FW_STATE) = 3; c->started = 1; break;
    default: break;
    }
    ack(c, seq, 0);
}

static void tx_free(fake_chip *c, uint32_t token) {
    uint8_t p[20];
    memset(p, 0, sizeof(p));
    put32(p, 6u << 27 | 1u << 16 | sizeof(p));
    put32(p + 4, 4u << 16);
    put32(p + 8, 0x80000000u | MT_MONITOR_WCID);
    put32(p + 12, 0x40000000u | (uint32_t)c->tx_status << 28 | (c->tx_status ? 15u : 2u) << 24);
    put32(p + 16, 0x3fff8000u | token);
    deliver(c, RX_DATA, p, sizeof(p), 1);
}
void fake_release(fake_chip *c) {
    uint32_t i, n = c->nheld;
    c->nheld = 0;
    for (i = 0; i < n; ++i) tx_free(c, c->held[i]);
}
static void frame_out(fake_chip *c, const uint8_t *p) {
    uint32_t token = le16(p + 32) & 0x7fffu, size = le16(p + 44) & 0xfffu;
    const uint8_t *f = dma(c, le32(p + 40), size ? size : 1);
    if (!(le16(p + 32) & 0x8000u) || !(le16(p + 44) & 0x8000u) || (le32(p) & 0xffffu) != size + 32) c->faults++;
    if (f && c->nsent < FAKE_SENT) {
        memcpy(c->sent[c->nsent], f, size);
        c->sent_len[c->nsent++] = size;
    }
    if (c->hold_tx && c->nheld < FAKE_SENT) c->held[c->nheld++] = token;
    else tx_free(c, token);
}

static void ring_kick(fake_chip *c, uint32_t ring) {
    uint32_t count = REG(ring + 4);
    if (!count || !(REG(0xd4208u) & 1u)) return;
    while (REG(ring + 12) != REG(ring + 8)) {
        uint32_t index = REG(ring + 12), *d = descriptor(c, ring, index), n;
        const uint8_t *p;
        if (!d) return;
        n = (d[1] >> 16) & 0x3fffu;
        p = dma(c, d[0], n);
        if ((d[1] & 0xc0000000u) != 0x40000000u) c->faults++;
        REG(ring + 12) = (index + 1) % count;
        d[1] |= 0x80000000u;
        if (!p) return;
        if (ring == TX_CMD) command(c, p, n);
        else if (ring == TX_FWDL) { c->scatter_bytes += n; if (n > c->scatter_max) c->scatter_max = n; }
        else frame_out(c, p);
    }
}

static int rd(void *ctx, uint32_t o, uint32_t *v) {
    fake_chip *c = ctx;
    if (o >= 0x200000u || (o & 3u)) { c->faults++; return MT_INVALID; }
    *v = REG(o);
    return MT_OK;
}
static int wr(void *ctx, uint32_t o, uint32_t v) {
    fake_chip *c = ctx;
    if (o >= 0x200000u || (o & 3u)) { c->faults++; return MT_INVALID; }
    REG(o) = v;
    if (o == 0xe0010u) REG(o) = v & 1u ? 4u : 0u;
    if (o == 0xf0140u) { REG(o) = v & 1u ? v | 0x10u : v & ~0x10u; if (!(v & 1u)) REG(FW_STATE) = 0; }
    if (o >= TX_DATA && o < 0xd4540u) {
        if ((o & 15u) == 0) REG(o + 12) = 0;
        if ((o & 15u) == 8) {
            uint32_t ring = o & ~15u;
            if (ring == TX_DATA || ring == TX_CMD || ring == TX_FWDL) ring_kick(c, ring);
        }
    }
    return MT_OK;
}
static void barrier(void *ctx) { (void)ctx; }
static uint64_t ms(void *ctx) { return ((fake_chip *)ctx)->now_us / 1000u; }
static void pause_(void *ctx) { ((fake_chip *)ctx)->now_us += 100; }

void fake_io(fake_chip *c, mt_pcie_io *io) {
    memset(io, 0, sizeof(*io));
    io->context = c; io->read = rd; io->write = wr; io->barrier = barrier;
    io->milliseconds = ms; io->pause = pause_;
}
void fake_init(fake_chip *c, unsigned seed) {
    uint32_t i, j;
    memset(c, 0, sizeof(*c));
    c->regs = calloc(0x200000u / 4u, 4);
    c->view = calloc(MT_MEMORY_PAGES, 4096);
    /* never two neighbours, never in order: exactly what Windows hands out */
    for (i = 0; i < MT_MEMORY_PAGES; ++i) c->bus[i] = 0x10000000u + i * 0x4000u;
    srand(seed);
    for (i = MT_MEMORY_PAGES - 1; i > 0; --i) {
        uint32_t t = c->bus[i];
        j = (uint32_t)rand() % (i + 1);
        c->bus[i] = c->bus[j];
        c->bus[j] = t;
    }
}
void fake_free(fake_chip *c) { free(c->regs); free(c->view); }

void fake_air(fake_chip *c, const uint8_t *frame, uint32_t size, uint8_t channel, uint8_t rcpi) {
    uint8_t p[8192];
    uint32_t n = 32 + 16 + size; /* RXD, group 3 */
    memset(p, 0, 48);
    put32(p, 2u << 27 | n);
    put32(p + 4, 1u << 18);
    put32(p + 12, (uint32_t)channel << 8);
    put32(p + 32, 11u);           /* OFDM 6 Mb/s */
    put32(p + 40, 1u << 11);      /* OFDM */
    put32(p + 44, (uint32_t)rcpi | (uint32_t)(rcpi - 10u) << 8);
    memcpy(p + 48, frame, size);
    fake_data(c, p, n);
}
