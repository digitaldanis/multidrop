/* SPDX-License-Identifier: GPL-3.0-or-later */
/* See ../radio_client.h. One thread: OWL sends about ten frames a second by
 * itself, so the radio hears from us often enough. */
#include "../radio_client.h"

#include <errno.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/un.h>
#include <time.h>
#include <unistd.h>

#include "log.h"
#include "radio_link.h"

struct radio_client {
	int fd;
	int gone;
	uint32_t cookie;
	uint8_t channel;
	struct rl_hello hello;
	struct radio_client_stats stats;
	void (*on_disconnect)(void);
	uint8_t frame[RADIO_CLIENT_MAX_FRAME]; /* seen by radio_client_has_frame */
	int frame_len;
};

static void disconnected(struct radio_client *c) {
	if (c->gone)
		return;
	c->gone = 1;
	log_warn("the radio is gone");
	c->on_disconnect();
}

static int write_msg(struct radio_client *c, uint16_t type, const void *a, size_t alen, const void *b, size_t blen) {
	uint8_t header[RL_HEADER_SIZE];
	struct iovec parts[3] = {{header, sizeof(header)}, {(void *) a, alen}, {(void *) b, blen}};
	struct msghdr message = {.msg_iov = parts, .msg_iovlen = 3};
	if (c->gone || alen + blen > RL_MAX_PAYLOAD)
		return -1;
	rl_put_header(header, sizeof(header), type, (uint32_t) (alen + blen));
	return sendmsg(c->fd, &message, MSG_NOSIGNAL) < 0 ? -1 : 0;
}

static void on_tx_status(struct radio_client *c, const struct rl_tx_status *s) {
	if (s->result == RL_TXR_REFUSED)
		c->stats.tx_refused++;
	else if (s->result != RL_TXR_DONE)
		c->stats.tx_lost++;
	else if (s->acked == RL_ACK_YES)
		c->stats.tx_acked++;
	else if (s->acked == RL_ACK_NO)
		c->stats.tx_not_acked++;
	else
		c->stats.tx_no_ack_requested++;
	if (s->result == RL_TXR_REFUSED)
		log_debug("radio refused TX %u: error %d", s->cookie, s->error);
}

static void on_channel(struct radio_client *c, const struct rl_channel *answer) {
	c->channel = answer->channel;
	if (answer->ok) {
		c->stats.channel_switches++;
	} else {
		c->stats.channel_failures++;
		log_warn("radio could not switch channel; still on %u", answer->channel);
	}
}

/* Reads until there is a frame (its length) or nothing left (0). */
static int next_frame(struct radio_client *c) {
	static uint8_t message[RL_MAX_MESSAGE];
	const uint8_t *p = message + RL_HEADER_SIZE;
	while (!c->gone) {
		struct rl_header h;
		struct rl_tx_status status;
		struct rl_channel channel;
		ssize_t n = recv(c->fd, message, sizeof(message), MSG_DONTWAIT);
		if (n < 0 && (errno == EAGAIN || errno == EINTR))
			return 0;
		if (n <= 0) {
			disconnected(c);
			return 0;
		}
		if (rl_get_header(message, (size_t) n, &h) != 0)
			continue;
		if (h.type == RL_RX && h.length <= RADIO_CLIENT_MAX_FRAME) {
			c->stats.rx_frames++;
			memcpy(c->frame, p, h.length);
			return (int) h.length;
		}
		if (h.type == RL_TX_STATUS && rl_get_tx_status(p, h.length, &status) == 0)
			on_tx_status(c, &status);
		else if (h.type == RL_CHANNEL && rl_get_channel(p, h.length, &channel) == 0)
			on_channel(c, &channel);
		else if (h.type == RL_BYE) {
			log_warn("the radio said goodbye (reason %u)", h.length ? p[0] : 0);
			disconnected(c);
		}
	}
	return 0;
}

/* The radio says HELLO when the card is up, which takes it some seconds. */
static int read_hello(struct radio_client *c, unsigned timeout_ms) {
	uint8_t message[RL_HEADER_SIZE + RL_HELLO_SIZE + 64];
	struct pollfd p = {c->fd, POLLIN, 0};
	struct rl_header h;
	ssize_t n = poll(&p, 1, (int) timeout_ms) == 1 ? recv(c->fd, message, sizeof(message), 0) : -1;
	return n > 0 && rl_get_header(message, (size_t) n, &h) == 0 && h.type == RL_HELLO ?
		rl_get_hello(message + RL_HEADER_SIZE, h.length, &c->hello) : -1;
}

struct radio_client *radio_client_open(const char *path, void (*on_disconnect)(void), unsigned timeout_ms) {
	struct radio_client *c = calloc(1, sizeof(*c));
	struct sockaddr_un address = {.sun_family = AF_UNIX};
	int size = 1 << 20;
	if (!c)
		return NULL;
	c->on_disconnect = on_disconnect;
	snprintf(address.sun_path, sizeof(address.sun_path), "%s", path);
	c->fd = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC, 0);
	while (c->fd >= 0 && connect(c->fd, (struct sockaddr *) &address, sizeof(address)) != 0) {
		if (timeout_ms < 250) {
			log_error("no radio at %s: %s", path, strerror(errno));
			radio_client_close(c);
			return NULL;
		}
		timeout_ms -= 250;
		nanosleep(&(struct timespec) {0, 250000000}, NULL);
	}
	if (c->fd < 0 || read_hello(c, timeout_ms) != 0 || c->hello.version != RL_VERSION) {
		log_error("the radio sent no valid HELLO");
		radio_client_close(c);
		return NULL;
	}
	(void) setsockopt(c->fd, SOL_SOCKET, SO_SNDBUF, &size, sizeof(size));
	c->channel = c->hello.channel;
	return c;
}

void radio_client_close(struct radio_client *c) {
	if (!c)
		return;
	if (c->fd >= 0)
		close(c->fd);
	free(c);
}

int radio_client_fd(const struct radio_client *c) {
	return c->fd;
}

uint8_t radio_client_channel(const struct radio_client *c) {
	return c->channel;
}

uint8_t radio_client_width_mhz(const struct radio_client *c) {
	return c->hello.width_mhz;
}

const uint8_t *radio_client_address(const struct radio_client *c) {
	return c->hello.addr;
}

int radio_client_tx_allowed(const struct radio_client *c) {
	return c->hello.tx_allowed;
}

int radio_client_has_frame(struct radio_client *c) {
	if (!c->frame_len)
		c->frame_len = next_frame(c);
	return c->frame_len != 0;
}

int radio_client_pop(struct radio_client *c, uint8_t *frame) {
	int len = radio_client_has_frame(c) ? c->frame_len : 0;
	memcpy(frame, c->frame, (size_t) len);
	c->frame_len = 0;
	return len;
}

int radio_client_tx(struct radio_client *c, const uint8_t *buf, uint32_t len) {
	uint32_t id = c->cookie++;
	uint8_t cookie[4] = {(uint8_t) id, (uint8_t) (id >> 8), (uint8_t) (id >> 16), (uint8_t) (id >> 24)};
	if (write_msg(c, RL_TX, cookie, sizeof(cookie), buf, len) != 0)
		return -1;
	c->stats.tx_sent++;
	return 0;
}

int radio_client_set_channel(struct radio_client *c, uint8_t channel) {
	return write_msg(c, RL_SET_CHANNEL, &channel, 1, NULL, 0);
}

int radio_client_set_bssid_filter(struct radio_client *c, const uint8_t bssid[6]) {
	return write_msg(c, RL_SET_BSSID_FILTER, bssid, 6, NULL, 0);
}

unsigned radio_client_in_flight(struct radio_client *c) {
	const struct radio_client_stats *s = &c->stats;
	unsigned long long done = s->tx_acked + s->tx_not_acked + s->tx_no_ack_requested + s->tx_refused + s->tx_lost;
	return s->tx_sent > done ? (unsigned) (s->tx_sent - done) : 0u;
}

void radio_client_get_stats(struct radio_client *c, struct radio_client_stats *out) {
	*out = c->stats;
}
