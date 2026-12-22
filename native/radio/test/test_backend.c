/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Each chip's backend against that chip's stand-in. Built once per card. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../backend.h"
#include "radio_link.h"

static int checks, failures;
#define CHECK(x) do { checks++; if (!(x)) { failures++; printf("line %d: %s\n", __LINE__, #x); } } while (0)

static const uint8_t US[6] = {2, 0, 0, 0, 0, 1}, PEER[6] = {2, 0, 0, 0, 0, 2};
static const uint8_t AWDL[6] = {0x00, 0x25, 0x00, 0xff, 0x94, 0x73};

static uint32_t mpdu(uint8_t *f, const uint8_t *to, const uint8_t *from, uint32_t body) {
    memset(f, 0, 24 + body);
    f[0] = 0xd0;
    memcpy(f + 4, to, 6);
    memcpy(f + 10, from, 6);
    memcpy(f + 16, AWDL, 6);
    for (uint32_t i = 0; i < body; i++) f[24 + i] = (uint8_t)(i * 7);
    return 24 + body;
}

#ifdef CARD_MT7921
#include "fake_chip.h"
#include "rig.h"
#include "rx_builder.h"
#define RADIO backend_mt7921
static struct rig rig;
static int set_up(struct radio_setup *s, const char *firmware) {
    if (rig_init_paged(&rig) != 0) return -1;
    if (firmware && strcmp(firmware, "mt7922") == 0) {
        fake_be_mt7922(rig.f);
        rig.ram[rig.ram_len - 36u] = 0x10; /* the chip the file is for */
    }
    s->hal = mock_hal(&rig.m);
    s->patch = rig.patch; s->patch_len = rig.patch_len;
    s->ram = rig.ram; s->ram_len = rig.ram_len;
    return 0;
}
static void air(const uint8_t *frame, uint32_t len, uint8_t channel, int fcs) {
    static uint8_t p[8192];
    struct rxb b;
    memset(&b, 0, sizeof(b));
    b.ch_freq = channel; b.g3 = 1; b.prxv0 = 1u << 24 | 11u; b.rcpi[0] = b.rcpi[1] = 120; /* -50 dBm */
    b.append_fcs = fcs; b.frame = frame; b.frame_len = len;
    CHECK(fake_inject(rig.f, 2, p, rxb_build(&b, p, sizeof(p))) == 1);
}
static void nobody_hears(int on) { rig.f->tx_mode = on ? FAKE_TX_NOACK : FAKE_TX_ACK; }
/* A few at a time: the event ring has no room for all of them at once. */
static void pump(void) {
    unsigned rest, few;
    if (rig.f->tx_mode == FAKE_TX_DEFER || !rig.f->n_deferred) return;
    few = rig.f->n_deferred < 4 ? rig.f->n_deferred : 4;
    rest = rig.f->n_deferred - few;
    rig.f->n_deferred = few;
    fake_tx_release(rig.f);
    memmove(rig.f->deferred, rig.f->deferred + few, rest * sizeof(rig.f->deferred[0]));
    rig.f->n_deferred = rest;
}
static void hold(int on) { rig.f->tx_mode = on ? FAKE_TX_DEFER : FAKE_TX_ACK; }
static uint32_t radiated(void) { return rig.f->n_air; }
static const uint8_t *last_frame(uint32_t *len) { *len = rig.f->air[rig.f->n_air - 1].len; return rig.f->air[rig.f->n_air - 1].bytes; }
static int in_order(void) { return rig_check_no_violations(&rig) == 0; }
static const uint8_t *address(void) { return rig.f->dev_mac; }
static uint8_t tuned(void) { return rig.f->channel; }
static void pass_time(uint32_t us) { mock_advance(&rig.m, us); }
static void kill_card(void) { rig.f->bus_dead_after = 1; }
#else
#include "../../mt7925/test/fake_chip.h"
#define RADIO backend_mt7925
static fake_chip fake;
static mt_pcie_io io;
static uint8_t *files[2];
static uint32_t rr(void *c, uint32_t o) { uint32_t v = 0xffffffffu; (void)c; if (!fake.mute) io.read(io.context, o, &v); return v; }
static void wr(void *c, uint32_t o, uint32_t v) { (void)c; if (!fake.mute) io.write(io.context, o, v); }
static void nap(void *c, uint32_t us) { (void)c; fake.now_us += us; }
static uint64_t now(void *c) { (void)c; return fake.now_us; }
static void quiet(void *c, enum mt_log_level l, const char *m) { (void)c; (void)l; (void)m; }
static struct mt_hal hal;
static uint8_t *load(const char *dir, const char *name, size_t *n) {
    char path[1024];
    FILE *f;
    uint8_t *b;
    snprintf(path, sizeof(path), "%s/%s", dir, name);
    if (!(f = fopen(path, "rb"))) return NULL;
    b = malloc(4u << 20);
    *n = fread(b, 1, 4u << 20, f);
    fclose(f);
    return b;
}
static int set_up(struct radio_setup *s, const char *firmware) {
    if (!firmware) return 1;
    if (files[0]) { /* a second time */
        fake_free(&fake);
        free(files[0]);
        free(files[1]);
    }
    fake_init(&fake, 5);
    fake_io(&fake, &io);
    hal = (struct mt_hal){&fake, rr, wr, nap, now, quiet, fake.view, 0, MT_MEMORY_PAGES * 4096u, fake.bus};
    s->hal = &hal;
    s->patch = files[0] = load(firmware, "WIFI_MT7925_PATCH_MCU_1_1_hdr.bin", &s->patch_len);
    s->ram = files[1] = load(firmware, "WIFI_RAM_CODE_MT7925_1_1.bin", &s->ram_len);
    return s->patch && s->ram ? 0 : -1;
}
static uint32_t crc(const uint8_t *p, uint32_t n) {
    uint32_t c = 0xffffffffu;
    while (n--) { c ^= *p++; for (int i = 0; i < 8; i++) c = c >> 1 ^ (c & 1 ? 0xedb88320u : 0); }
    return ~c;
}
static void air(const uint8_t *frame, uint32_t len, uint8_t channel, int fcs) {
    static uint8_t p[8192];
    memcpy(p, frame, len);
    if (fcs) { uint32_t c = crc(frame, len); for (int i = 0; i < 4; i++) p[len++] = (uint8_t)(c >> 8 * i); }
    fake_air(&fake, p, len, channel, 120);
}
static void nobody_hears(int on) { fake.tx_status = on; }
static void hold(int on) { fake.hold_tx = on; if (!on) fake_release(&fake); }
static void pump(void) {}
static uint32_t radiated(void) { return fake.nsent; }
static const uint8_t *last_frame(uint32_t *len) { *len = fake.sent_len[fake.nsent - 1]; return fake.sent[fake.nsent - 1]; }
static int in_order(void) { return fake.faults == 0; }
static const uint8_t *address(void) { return fake.own; }
static uint8_t tuned(void) { return fake.channel; }
static void pass_time(uint32_t us) { fake.now_us += us; }
static void kill_card(void) { fake.mute = 1; }
#endif

/* The server's loop: listen, then ask what became of the frames. */
static int next_done(struct radio_done *d) {
    struct radio_frame f;
    for (int i = 0; i < 50; i++) {
        int r;
        pump();
        if ((r = RADIO.receive(&f)) < 0) return r;
        if ((r = RADIO.done(d)) != RADIO_NOTHING) return r;
        pass_time(100);
    }
    return RADIO_NOTHING;
}

int main(int argc, char **argv) {
    struct radio_setup setup;
    struct radio_frame f;
    struct radio_done d;
    struct stop_op stop[STOP_LIST_MAX];
    uint8_t frame[4096];
    uint32_t len, before;
    size_t n;
    int r;

    memset(&setup, 0, sizeof(setup));
    r = set_up(&setup, argc > 1 ? argv[1] : NULL);
    if (r) {
        puts(r > 0 ? "skipped: needs the folder with the firmware" : "cannot set up");
        return r > 0 ? 77 : 1;
    }
    setup.channel = 44;
    memcpy(setup.mac, US, 6);
    memcpy(setup.country, "DE", 3);
    setup.max_half_dbm = 28;

    n = RADIO.stop_list(stop, STOP_LIST_MAX);
    CHECK(n > 5 && n <= STOP_LIST_MAX);
    CHECK(RADIO.stop_list(stop, 3) == 0); /* all or nothing */
    for (size_t i = 0; i < n; i++) CHECK(stop[i].offset < RADIO.bar_bytes && stop[i].kind >= 1 && stop[i].kind <= 4);

    r = RADIO.start(&setup);
    CHECK(r == RADIO_OK);
    if (r) {
        puts(RADIO.error());
        return 1;
    }
    CHECK(memcmp(address(), US, 6) == 0);
    CHECK(RADIO.channel() == 44 && tuned() == 44);
    CHECK(RADIO.receive(&f) == RADIO_NOTHING);

    /* in */
    len = mpdu(frame, US, PEER, 300);
    for (int fcs = 0; fcs < 2; fcs++) {
        air(frame, len, 44, fcs);
        CHECK(RADIO.receive(&f) == RADIO_ONE);
        CHECK(f.len == len || (fcs && f.len == len + 4)); /* the MT7921 is told not to keep it */
        CHECK(memcmp(f.data, frame, len) == 0);
        CHECK(f.channel == 44 && f.has_signal && (f.signal_dbm == -50 || f.signal_dbm == -47) && /* best or both antennas */
              f.rate_500k == 12);
        CHECK(RADIO.receive(&f) == RADIO_NOTHING);
    }

    /* out */
    len = mpdu(frame, PEER, US, 1000);
    before = radiated();
    CHECK(RADIO.transmit(frame, len, 48, 4711) == RADIO_OK);
    CHECK(next_done(&d) == RADIO_ONE);
    CHECK(d.cookie == 4711 && d.result == RL_TXR_DONE && d.acked == RL_ACK_YES && d.attempts >= 1);
    CHECK(radiated() == before + 1);
    {
        uint32_t got;
        const uint8_t *p = last_frame(&got);
        CHECK(got == len && memcmp(p, frame, len) == 0);
    }
    nobody_hears(1);
    CHECK(RADIO.transmit(frame, len, 24, 4712) == RADIO_OK);
    CHECK(next_done(&d) == RADIO_ONE && d.cookie == 4712 && d.acked == RL_ACK_NO);
    nobody_hears(0);
    len = mpdu(frame, (const uint8_t *)"\xff\xff\xff\xff\xff\xff", US, 60);
    CHECK(RADIO.transmit(frame, len, 24, 4713) == RADIO_OK);
    CHECK(next_done(&d) == RADIO_ONE && d.cookie == 4713 && d.acked == RL_ACK_NOT_REQUESTED);
    len = mpdu(frame, PEER, US, RADIO.max_frame - 24u);
    CHECK(RADIO.transmit(frame, len, 24, 1) == RADIO_OK && next_done(&d) == RADIO_ONE);
    CHECK(RADIO.transmit(frame, 20, 24, 2) == RADIO_REFUSED && RADIO.error()[0]);

    /* full, then room again, and every cookie comes back once */
    {
        static uint8_t seen[1000];
        unsigned sent = 0, back = 0;
        hold(1);
        len = mpdu(frame, PEER, US, 100);
        while (sent < 1000 && (r = RADIO.transmit(frame, len, 24, sent)) == RADIO_OK) sent++;
        CHECK(r == RADIO_BUSY && sent >= 8 && sent < 1000);
        CHECK(next_done(&d) == RADIO_NOTHING);
        hold(0);
        while (next_done(&d) == RADIO_ONE) {
            CHECK(d.cookie < sent && !seen[d.cookie]);
            seen[d.cookie % 1000] = 1;
            back++;
        }
        CHECK(back == sent);
        CHECK(RADIO.transmit(frame, len, 24, 5) == RADIO_OK && next_done(&d) == RADIO_ONE);
        /* never reported: given up on, once */
        hold(1);
        CHECK(RADIO.transmit(frame, len, 24, 6) == RADIO_OK);
        CHECK(next_done(&d) == RADIO_NOTHING);
        pass_time(2500000);
        CHECK(next_done(&d) == RADIO_ONE && d.cookie == 6 && d.result == RL_TXR_LOST && d.acked == RL_ACK_UNKNOWN);
        hold(0); /* ... and now it does come */
        CHECK(next_done(&d) == RADIO_NOTHING);
    }

#ifndef CARD_MT7921
    /* The firmware turns interrupts on again: off within a second. */
    fake.regs[0xd4204u / 4] = fake.regs[0x10188u / 4] = 7;
    pass_time(500000);
    CHECK(RADIO.receive(&f) == RADIO_NOTHING);
    CHECK(fake.regs[0xd4204u / 4] == 0 && fake.regs[0x10188u / 4] == 0);
#endif

    /* channels */
    CHECK(RADIO.set_channel(6) == RADIO_OK && RADIO.channel() == 6 && tuned() == 6);
    air(frame, mpdu(frame, US, PEER, 40), 6, 0);
    CHECK(RADIO.receive(&f) == RADIO_ONE && f.channel == 6);
    CHECK(RADIO.set_channel(200) == RADIO_REFUSED && RADIO.channel() == 6);
    CHECK(RADIO.may_send(6) && RADIO.may_send(44) && !RADIO.may_send(52) && !RADIO.may_send(14) && !RADIO.may_send(0));

#ifndef CARD_MT7921
    /* Never hears of anything again: an error, not busy for ever. */
    hold(1);
    len = mpdu(frame, PEER, US, 100);
    while (RADIO.transmit(frame, len, 24, 7) == RADIO_OK) {}
    pass_time(2500000);
    while (next_done(&d) == RADIO_ONE) CHECK(d.result == RL_TXR_LOST);
    CHECK(RADIO.transmit(frame, len, 24, 8) == RADIO_FAILED);
    hold(0);

    /* A country the firmware has no rules for still gets the general ones. */
    RADIO.stop();
    CHECK(set_up(&setup, argv[1]) == 0);
    memcpy(setup.country, "GG", 3);
    setup.channel = 6;
    CHECK(RADIO.start(&setup) == RADIO_OK && RADIO.may_send(6));
#endif
    CHECK(in_order());
    kill_card();
    pass_time(1000000);
    r = RADIO_NOTHING;
    for (int i = 0; i < 100 && r != RADIO_FAILED; i++) {
        r = RADIO.receive(&f);
        if (r != RADIO_FAILED) r = RADIO.transmit(frame, mpdu(frame, PEER, US, 40), 24, 9);
        if (r != RADIO_FAILED) r = RADIO.done(&d);
        pass_time(100000);
    }
    CHECK(r == RADIO_FAILED && RADIO.error()[0]); /* pulled out: noticed */
    RADIO.stop();
    RADIO.stop();
    printf("%s: %d checks, %d failed\n", RADIO.name, checks, failures);
    return failures != 0;
}
