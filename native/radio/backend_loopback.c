/* SPDX-License-Identifier: GPL-3.0-or-later */
/* A radio without a card, for tests. Alone, it hears an AWDL frame of a peer
 * that does not exist every 100 ms, and in between a beacon the server has to
 * drop; nobody acknowledges anything. With `air` two of them hear each other:
 * the frames then travel over UDP, on this computer or to another one. Like a
 * card, it repeats what was not acknowledged and passes on nothing twice. */
#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include "backend.h"

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <winsock2.h>
#include <ws2tcpip.h>
typedef SOCKET sock;
#define NO_SOCK INVALID_SOCKET
#define close_sock closesocket
#else
#include <arpa/inet.h>
#include <fcntl.h>
#include <netinet/in.h>
#include <sys/socket.h>
#include <unistd.h>
typedef int sock;
#define NO_SOCK (-1)
#define close_sock close
#endif

#include "log.h"
#include "radio_link.h"

#define FRAME_MAX 4032u
#define PENDING 64u
#define ACK_WAIT_US 15000u
#define ATTEMPTS 8u
#define HEARD 1024u                 /* numbers of the last frames, to notice repeated ones */
enum { AIR_FRAME = 1, AIR_ACK = 2 };
#define AIR_HEADER 8u               /* kind, channel, rate, number, part (and LAST_PART) */
#define LAST_PART 0x80u
#define PART 1400u                  /* on the way to WSL Windows loses many larger ones, always the same */

static uint8_t mac[6], tuned;
static char problem[160];
static struct {
    struct radio_done done;
    uint64_t sent, due;
    uint32_t number, len;
    uint8_t slot, rate_500k;        /* slot: in `on_air` */
} pending[PENDING];
static uint8_t on_air[PENDING][FRAME_MAX], slot_used[PENDING];
static uint32_t heard[HEARD];
static uint8_t incoming[FRAME_MAX];
static uint32_t incoming_number, incoming_len;
static uint8_t incoming_part;       /* the one we wait for */
static unsigned pending_count;
static uint32_t next_number;
static uint64_t next_fake;
static unsigned fakes;
static uint8_t packet[FRAME_MAX];
static sock air = NO_SOCK;

static void put32(uint8_t *p, uint32_t v) {
    for (int i = 0; i < 4; i++) p[i] = (uint8_t)(v >> (8 * i));
}
static uint32_t get32(const uint8_t *p) {
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 | (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

static void stop(void) {
    if (air == NO_SOCK) return;
    close_sock(air);
    air = NO_SOCK;
#ifdef _WIN32
    WSACleanup();
#endif
}

static int start(const struct radio_setup *setup) {
    struct sockaddr_in own, other;
    unsigned mine, theirs;
    char host[16] = "127.0.0.1";
    int room = 1 << 20;             /* for all that can be on its way, or it is repeated, out of order */
    memcpy(mac, setup->mac, 6);
    tuned = setup->channel;
    pending_count = 0;
    memset(slot_used, 0, sizeof(slot_used));
    memset(heard, 0, sizeof(heard));
    if (!setup->air) return RADIO_OK;
#ifdef _WIN32
    WSADATA wsa;
    if (WSAStartup(MAKEWORD(2, 2), &wsa) != 0) return RADIO_FAILED;
#endif
    memset(&own, 0, sizeof(own));
    own.sin_family = AF_INET;
    other = own;
    if (sscanf(setup->air, "%u:%u@%15s", &mine, &theirs, host) < 2 || mine > 65535 || theirs > 65535 ||
        inet_pton(AF_INET, host, &other.sin_addr) != 1) {
        snprintf(problem, sizeof(problem), "--air wants two UDP ports, not \"%s\"", setup->air);
        return RADIO_FAILED;
    }
    own.sin_addr.s_addr = htonl(strchr(setup->air, '@') ? INADDR_ANY : INADDR_LOOPBACK);
    own.sin_port = htons((uint16_t)mine);
    other.sin_port = htons((uint16_t)theirs);
    air = socket(AF_INET, SOCK_DGRAM, 0);
    if (air == NO_SOCK || bind(air, (struct sockaddr *)&own, sizeof(own)) != 0) {
        snprintf(problem, sizeof(problem), "UDP port %u is taken", mine);
        return RADIO_FAILED;
    }
    if (connect(air, (struct sockaddr *)&other, sizeof(other)) != 0) { /* hears nobody else */
        snprintf(problem, sizeof(problem), "no way to %s", host);
        return RADIO_FAILED;
    }
    (void)setsockopt(air, SOL_SOCKET, SO_RCVBUF, (const char *)&room, sizeof(room));
#ifdef _WIN32
    u_long on = 1;
    ioctlsocket(air, FIONBIO, &on);
#else
    fcntl(air, F_SETFL, O_NONBLOCK);
#endif
    return RADIO_OK;
}

static void to_air(uint8_t kind, uint8_t rate_500k, uint32_t number, const uint8_t *frame, uint32_t len) {
    uint8_t p[AIR_HEADER + PART], part = 0;
    for (;; part++) {
        uint32_t n = len < PART ? len : PART;
        p[0] = kind;
        p[1] = tuned;
        p[2] = rate_500k;
        put32(p + 3, number);
        p[7] = (uint8_t)(part | (n == len ? LAST_PART : 0));
        if (n) memcpy(p + AIR_HEADER, frame, n);
        (void)send(air, (const char *)p, (int)(AIR_HEADER + n), 0);
        if (n == len) return;
        frame += n;
        len -= n;
    }
}

/* Puts frames together again. 1 when one is complete; if a part got lost the
 * sender repeats all of it. */
static int complete(uint32_t number, uint8_t part, const uint8_t *data, uint32_t n) {
    if (!(part & ~LAST_PART)) {
        incoming_number = number;
        incoming_len = incoming_part = 0;
    }
    if (number != incoming_number || (part & ~LAST_PART) != incoming_part || incoming_len + n > FRAME_MAX) return 0;
    memcpy(incoming + incoming_len, data, n);
    incoming_len += n;
    incoming_part++;
    return part & LAST_PART ? incoming_len >= 24u : 0;
}

static void fill(struct radio_frame *out, const uint8_t *frame, uint32_t len, uint8_t rate_500k) {
    memset(out, 0, sizeof(*out));
    out->data = frame;
    out->len = len;
    out->time_us = clock_us();
    out->channel = tuned;
    out->has_signal = 1;
    out->signal_dbm = -50;
    out->rate_500k = rate_500k;
}

static int from_air(struct radio_frame *out) {
    for (;;) {
        int n = (int)recv(air, (char *)packet, sizeof(packet), 0);
        uint32_t number;
        if (n < 0) return RADIO_NOTHING; /* also Windows' "nobody there yet" */
        if ((uint32_t)n < AIR_HEADER || packet[1] != tuned) continue;
        number = get32(packet + 3);
        if (packet[0] == AIR_ACK) {
            for (unsigned i = 0; i < pending_count; i++)
                if (pending[i].number == number && pending[i].done.acked == RL_ACK_NO) {
                    pending[i].done.acked = RL_ACK_YES;
                    pending[i].due = 0;
                }
        } else if (packet[0] == AIR_FRAME && complete(number, packet[7], packet + AIR_HEADER, (uint32_t)n - AIR_HEADER)) {
            if (memcmp(incoming + 4, mac, 6) == 0) to_air(AIR_ACK, packet[2], number, NULL, 0);
            if (heard[number % HEARD] == number) continue;
            heard[number % HEARD] = number;
            fill(out, incoming, incoming_len, packet[2]);
            return RADIO_ONE;
        }
    }
}

static int receive(struct radio_frame *out) {
    static const uint8_t peer[6] = {0x02, 0x0a, 0x0b, 0x0c, 0x0d, 0x0e};
    static const uint8_t awdl[6] = {0x00, 0x25, 0x00, 0xff, 0x94, 0x73};
    static const uint8_t sync[8] = {127, 0x00, 0x17, 0xf2, 8, 0x10, 0, 0};
    uint8_t *f = packet;
    int beacon = fakes & 1u;
    if (air != NO_SOCK) return from_air(out);
    if (clock_us() < next_fake) return RADIO_NOTHING;
    next_fake = clock_us() + 50000u;
    memset(f, 0, 40);
    f[0] = beacon ? 0x80 : 0xd0;
    memset(f + 4, 0xff, 6);
    memcpy(f + 10, peer, 6);
    memcpy(f + 16, beacon ? peer : awdl, 6);
    f[22] = (uint8_t)(fakes << 4);
    f[23] = (uint8_t)(fakes >> 4);
    fakes++;
    if (!beacon) memcpy(f + 24, sync, sizeof(sync));
    fill(out, f, beacon ? 36 : 40, 12);
    return RADIO_ONE;
}

static int transmit(const uint8_t *frame, uint32_t len, uint8_t rate_500k, uint32_t cookie) {
    int unicast = !(frame[4] & 1u);
    unsigned i = pending_count;
    if (i == PENDING) return RADIO_BUSY;
    memset(&pending[i], 0, sizeof(pending[i]));
    pending[i].done.cookie = cookie;
    pending[i].done.result = RL_TXR_DONE;
    pending[i].done.acked = unicast ? RL_ACK_NO : RL_ACK_NOT_REQUESTED;
    pending[i].done.attempts = unicast && air == NO_SOCK ? ATTEMPTS : 1;
    pending[i].number = ++next_number;
    pending[i].sent = clock_us();
    pending[i].due = pending[i].sent + (unicast ? ACK_WAIT_US : 1000u);
    pending_count++;
    if (air != NO_SOCK && len <= FRAME_MAX) {
        uint8_t slot = 0;
        while (slot_used[slot]) slot++; /* as many as there are pending ones */
        slot_used[slot] = 1;
        pending[i].slot = slot;
        pending[i].len = len;
        pending[i].rate_500k = rate_500k;
        memcpy(on_air[slot], frame, len);
        to_air(AIR_FRAME, rate_500k, next_number, frame, len);
    }
    return RADIO_OK;
}

static int done(struct radio_done *out) {
    uint64_t now = clock_us();
    for (unsigned i = 0; i < pending_count; i++) {
        if (pending[i].due > now) continue;
        if (pending[i].len && pending[i].done.acked == RL_ACK_NO && pending[i].done.attempts < ATTEMPTS) {
            to_air(AIR_FRAME, pending[i].rate_500k, pending[i].number, on_air[pending[i].slot], pending[i].len);
            pending[i].done.attempts++;
            pending[i].due = now + ACK_WAIT_US;
            continue;
        }
        if (pending[i].len) slot_used[pending[i].slot] = 0;
        *out = pending[i].done;
        out->elapsed_us = (uint32_t)(now - pending[i].sent);
        pending_count--;
        memmove(&pending[i], &pending[i + 1], (pending_count - i) * sizeof(pending[0]));
        return RADIO_ONE;
    }
    return RADIO_NOTHING;
}

static int set_channel(uint8_t channel) {
    if (!rl_channel_freq(channel, channel_band(channel))) {
        snprintf(problem, sizeof(problem), "there is no channel %u", channel);
        return RADIO_REFUSED;
    }
    tuned = channel;
    return RADIO_OK;
}

static int may_send(uint8_t channel) { return channel <= 13 || (channel >= 36 && channel <= 48) || channel == 149; }
static uint8_t current_channel(void) { return tuned; }
static const char *last_error(void) { return problem; }

const struct radio_backend backend_loopback = {
    "loopback", 0, 0, FRAME_MAX, NULL, start, stop,
    receive, transmit, done, set_channel, current_channel, may_send, last_error};
