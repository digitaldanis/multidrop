/* SPDX-License-Identifier: BSD-3-Clause-Clear */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "fake_chip.h"

static int failures, checks;
#define CHECK(x) do { ++checks; if (!(x)) { ++failures; printf("%s:%d: %s\n", __FILE__, __LINE__, #x); } } while (0)

typedef struct rig {
    fake_chip chip;
    mt_pcie_io io;
    mt_radio_memory memory;
    mt_mcu_runtime runtime;
    mt_chip control;
    mt_radio_session session;
    uint8_t scratch[MT_CLC_SCRATCH];
} rig;

static rig *rig_new(unsigned seed) {
    rig *r = calloc(1, sizeof(*r));
    fake_init(&r->chip, seed);
    fake_io(&r->chip, &r->io);
    CHECK(mt_radio_memory_prepare(&r->memory, r->chip.view, r->chip.bus, MT_MEMORY_PAGES, &r->runtime, &r->io) == MT_OK);
    return r;
}
static void rig_free(rig *r) { fake_free(&r->chip); free(r); }

static uint8_t *slurp(const char *dir, const char *name, uint32_t *size) {
    char path[1024];
    FILE *f;
    uint8_t *b;
    long n;
    snprintf(path, sizeof(path), "%s/%s", dir, name);
    f = fopen(path, "rb");
    if (!f) return NULL;
    fseek(f, 0, SEEK_END); n = ftell(f); fseek(f, 0, SEEK_SET);
    b = malloc((size_t)n);
    *size = (uint32_t)fread(b, 1, (size_t)n, f);
    fclose(f);
    return b;
}
static uint8_t *bundle(const char *dir, uint32_t *size, uint32_t *ram_at) {
    uint32_t ps, rs, i;
    uint8_t *p = slurp(dir, "WIFI_MT7925_PATCH_MCU_1_1_hdr.bin", &ps), *r = slurp(dir, "WIFI_RAM_CODE_MT7925_1_1.bin", &rs), *b;
    uint32_t head[4] = {0x3546574du, 1, 0, 0};
    if (!p || !r) { free(p); free(r); return NULL; }
    head[2] = ps; head[3] = rs;
    b = malloc(16 + ps + rs);
    for (i = 0; i < 16; ++i) b[i] = (uint8_t)(head[i / 4] >> (8 * (i % 4)));
    memcpy(b + 16, p, ps); memcpy(b + 16 + ps, r, rs);
    *size = 16 + ps + rs; *ram_at = 16 + ps;
    free(p); free(r);
    return b;
}

/* An AWDL-shaped frame: action (group address) or data (unicast). */
static uint32_t frame(uint8_t *f, int data, uint32_t size, uint32_t seq) {
    static const uint8_t bssid[6] = {0x00, 0x25, 0x00, 0xff, 0x94, 0x73};
    uint32_t i;
    memset(f, 0, 24);
    f[0] = data ? 0x08 : 0xd0;
    memset(f + 4, data ? 0x02 : 0xff, 6);
    memset(f + 10, 0x06, 6);
    memcpy(f + 16, bssid, 6);
    f[22] = (uint8_t)(seq << 4); f[23] = (uint8_t)(seq >> 4);
    for (i = 24; i < size; ++i) f[i] = (uint8_t)(i * 7 + seq);
    return size;
}

static void test_memory(void) {
    rig *r = calloc(1, sizeof(*r));
    uint32_t keep;
    fake_init(&r->chip, 1);
    fake_io(&r->chip, &r->io);
    CHECK(mt_radio_memory_prepare(&r->memory, r->chip.view, r->chip.bus, MT_MEMORY_PAGES - 1, &r->runtime, &r->io) == MT_INVALID);
    keep = r->chip.bus[7];
    r->chip.bus[7] = keep + 16;                /* not a page */
    CHECK(mt_radio_memory_prepare(&r->memory, r->chip.view, r->chip.bus, MT_MEMORY_PAGES, &r->runtime, &r->io) == MT_INVALID);
    r->chip.bus[7] = r->chip.bus[600];         /* the same page twice */
    CHECK(mt_radio_memory_prepare(&r->memory, r->chip.view, r->chip.bus, MT_MEMORY_PAGES, &r->runtime, &r->io) == MT_INVALID);
    rig_free(r);
    printf("pages the chip needs: %u (%u KiB)\n", MT_MEMORY_PAGES, MT_MEMORY_PAGES * 4);
}

static int start(rig *r, const uint8_t *b, uint32_t n, uint32_t channel) {
    mt_radio_config c = {{'D', 'E'}, {0, 0}, 1, channel, channel, 20, 0, 28};
    return mt_radio_start(&r->session, &r->control, &r->runtime, b, n, &c, r->scratch, sizeof(r->scratch));
}
static int next_frame(rig *r, mt_rx_frame *f) {
    uint32_t took = 1, tries;
    int e = MT_PENDING;
    for (tries = 0; tries < 2000 && took; ++tries) {
        e = mt_radio_receive_frame(&r->session, r->scratch, sizeof(r->scratch), f, &took);
        if (e != MT_PENDING) return e;
    }
    return e;
}

static void test_radio(const uint8_t *b, uint32_t n) {
    rig *r = rig_new(2);
    fake_chip *c = &r->chip;
    static const uint8_t mac[6] = {0x02, 1, 2, 3, 4, 5};
    uint8_t f[4096];
    mt_rx_frame got;
    mt_tx_done done;
    uint32_t token, i, size, sent;
    int e = start(r, b, n, 44);
    CHECK(e == MT_OK);
    if (e) printf("start failed: %d at stage %u (mac step %u, command 0x%x)\n", e, r->session.stage, r->runtime.mac_step, r->runtime.mcu.last_command);
    CHECK(c->faults == 0 && c->started && !c->sem_taken && c->channel == 44);
    CHECK(c->scatter_max <= MT_FW_CHUNK && c->scatter_bytes == r->session.firmware.bytes_sent);
    CHECK(c->max_command_bytes <= 4096);
    printf("bring-up: %u firmware bytes, largest command %u bytes\n", c->scatter_bytes, c->max_command_bytes);
    CHECK(mt_radio_set_address(&r->session, mac) == MT_OK && memcmp(c->own, mac, 6) == 0);

    /* received frames: content, channel, better antenna, rate */
    for (i = 0; i < 1000; ++i) {
        size = frame(f, i & 1, 40 + (i * 37) % 3900, i);
        fake_air(c, f, size, 44, 100);
        CHECK(next_frame(r, &got) == MT_OK);
        CHECK(got.size == size && got.data && memcmp(got.data, f, size) == 0);
        CHECK(got.channel == 44 && got.has_signal && got.signal_dbm == -60 && got.mode == 1 && got.rate == 11);
    }
    /* a neighbour's jumbo frame over three buffers is skipped, the next one arrives */
    c->events_as_fragments = 3;
    size = frame(f, 1, 3000, 1);
    fake_air(c, f, size, 44, 100);
    size = frame(f, 0, 100, 2);
    fake_air(c, f, size, 44, 100);
    CHECK(next_frame(r, &got) == MT_OK && got.size == 100);
    CHECK(r->runtime.data_rx.dropped == 1 && !r->runtime.data_rx.fault);

    /* transmit: every size, many rounds, ACK result per frame */
    sent = c->nsent;
    for (i = 0; i < 400; ++i) {
        c->tx_status = i % 3 == 0;
        size = i == 0 ? MT_TX_PAYLOAD_MAX : 30 + (i * 53) % (MT_TX_PAYLOAD_MAX - 30);
        frame(f, 1, size, i);
        CHECK(mt_radio_transmit(&r->session, f, size, 20, 0, &token) == MT_OK);
        CHECK(next_frame(r, &got) == MT_PENDING);
        CHECK(mt_raw_tx_take_done(r->runtime.data_tx, &done) == 1);
        CHECK(done.token == token && done.acked == (i % 3 != 0) && done.attempts == (i % 3 ? 2u : 15u));
        CHECK(c->sent_len[sent + i] == size && memcmp(c->sent[sent + i], f, size) == 0);
    }
    CHECK(mt_radio_transmit(&r->session, f, MT_TX_PAYLOAD_MAX + 1, 20, 0, &token) == MT_INVALID);
    CHECK(r->memory.queue.inflight == 0);

    /* a full queue says so, and a channel switch waits for it */
    c->hold_tx = 1; c->tx_status = 0;
    for (i = 0; i < 200; ++i) {
        frame(f, 1, 60, i);
        e = mt_radio_transmit(&r->session, f, 60, 20, 0, &token);
        if (e) break;
    }
    CHECK(e == MT_FULL && i == MT_DATA_TX_TOKENS);
    CHECK(mt_radio_channel(&r->session, 36, 36, 20) == MT_PENDING);
    fake_release(c); c->hold_tx = 0;
    CHECK(next_frame(r, &got) == MT_PENDING);
    for (i = 0; mt_raw_tx_take_done(r->runtime.data_tx, &done); ++i) CHECK(done.acked == 1);
    CHECK(i == MT_DATA_TX_TOKENS && !r->memory.queue.done_lost);
    CHECK(mt_radio_channel(&r->session, 36, 36, 20) == MT_OK && c->channel == 36);
    CHECK(mt_radio_channel(&r->session, 6, 6, 20) == MT_OK && c->channel == 6);
    /* outside the country's rules: refused, radio keeps running */
    CHECK(mt_radio_channel(&r->session, 149, 149, 20) == MT_INVALID && c->channel == 6);
    CHECK(mt_radio_transmit(&r->session, f, 60, 20, 0, &token) == MT_OK);

    CHECK(mt_radio_stop(&r->session) == MT_OK && r->control.quiescent);
    CHECK((c->regs[0xd4208u / 4] & 5u) == 0);
    CHECK(mt_radio_transmit(&r->session, f, 60, 20, 0, &token) == MT_INVALID);
    CHECK(c->faults == 0);
    rig_free(r);

    /* firmware that stops talking: an error in bounded time, and DMA is off */
    r = rig_new(3);
    CHECK(start(r, b, n, 6) == MT_OK);
    r->chip.mute = 1;
    CHECK(mt_radio_channel(&r->session, 11, 11, 20) == MT_FW_TIMEOUT);
    CHECK(r->session.stopped && r->control.quiescent && (r->chip.regs[0xd4208u / 4] & 5u) == 0);
    rig_free(r);
}

/* Every country the firmware knows has to fit a one-page command. */
static void test_countries(const uint8_t *ram, uint32_t size) {
    uint8_t *out = malloc(MT_CLC_SCRATCH), a[2];
    uint32_t hw, known = 0, largest = 0;
    int n;
    for (hw = 0; hw < 4; ++hw)
        for (a[0] = 'A'; a[0] <= 'Z'; ++a[0])
            for (a[1] = 'A'; a[1] <= 'Z'; ++a[1]) {
                n = mt_regd_request(ram, size, hw, a, out, MT_CLC_SCRATCH);
                if (n <= 0) continue;
                ++known;
                if ((uint32_t)n > largest) largest = (uint32_t)n;
            }
    printf("countries: %u tables, largest request %u bytes\n", known, largest);
    CHECK(known > 50 && largest + 48 <= MT_SLOT_BYTES);
    free(out);
}
static void test_power_tables(const uint8_t *b, uint32_t n, const uint8_t *ram, uint32_t rs) {
    /* the largest power table over all hardware variants, sent for real */
    static const char *const list[] = {"DE", "US", "GB", "FR", "AT", "CH", "JP", "CN", "KR", "BR", "IN", "AU", "CA", "00"};
    uint32_t i, hw, ok = 0;
    for (hw = 0; hw < 4; ++hw)
        for (i = 0; i < sizeof(list) / sizeof(list[0]); ++i) {
            rig *r = rig_new(10 + i);
            mt_clc_result result;
            int e;
            CHECK(mt_chip_start(&r->control, &r->runtime) == MT_OK);
            { mt_fw_preflight p; uint32_t ps; mt_fw_result fw;
              CHECK(mt_fw_preflight_bundle(b, n, &p) == MT_OK);
              ps = n - 16 - rs;
              CHECK(mt_fw_boot(b + 16, ps, ram, rs, &r->runtime.firmware, &fw) == MT_OK); }
            e = mt_clc_power_apply(&r->runtime, ram, rs, hw, (const uint8_t *)list[i], 1, r->scratch, sizeof(r->scratch), &result);
            if (!e) ++ok;
            else if (r->chip.uni[0x2c]) {
                printf("power table %s, variant %u: error %d\n", list[i], hw, e);
                CHECK(!"a power table did not fit");
            }
            CHECK(!r->chip.faults);
            if (!i && !e) printf("variant %u: %u power table(s), largest command %u bytes\n", hw, result.requests_sent, r->chip.max_command_bytes);
            rig_free(r);
        }
    CHECK(ok > 0);
}

int main(int argc, char **argv) {
    uint32_t n = 0, at = 0;
    uint8_t *b;
    test_memory();
    b = argc > 1 ? bundle(argv[1], &n, &at) : NULL;
    if (!b) {
        printf("no firmware given (test_mt7925 <folder>): only the offline part ran\n");
        if (argc > 1) return 1;
    } else {
        test_countries(b + at, n - at);
        test_power_tables(b, n, b + at, n - at);
        test_radio(b, n);
        free(b);
    }
    printf("%d checks, %d failed\n", checks, failures);
    return failures ? 1 : 0;
}
