/* SPDX-License-Identifier: GPL-3.0-or-later */
/* In place of OWL's daemon/io.c: the "WLAN device" is multidrop-radio, reached
 * over its pipe, and the host device a network adapter (host_if.h).
 *
 * From raph559/winawdl, awdl/win/io_win.c @ 0db7031, as changed in mtdrop (the
 * radio chooses the address, waiting for the radio, how late frames are); both
 * GPL-3.0-or-later. Changed for MultiDrop: runs on Linux as well, names of the
 * pipe and of the adapter. */
#include "io.h"

#include <errno.h>
#include <string.h>

#include <ev.h>

#include "frame_fixup.h"
#include "host_frame.h"
#include "host_if.h"
#include "internal.h"
#include "log.h"
#include "netutils.h"
#include "radio_client.h"
#include "radio_link.h"
#include "service_bridge.h"
#include "state.h"
#include "tcp_merge.h"

/* core.c hands io_state.wlan_handle to pcap_dispatch, so that is where the
 * radio connection lives. */
struct pcap {
	struct radio_client *radio;
};

static struct pcap wlan;
/* NULL when the adapter could not be created; data frames are then dropped. */
static struct host_if *host;

/* OWL's unicast hand-over asks how much the radio still holds (owl/daemon/core.c). */
unsigned awdl_radio_in_flight(void) {
	struct radio_client *r = radio_connection();
	return r ? radio_client_in_flight(r) : 0u;
}

struct radio_client *radio_connection(void) {
	return wlan.radio;
}

/* However long frames keep coming, joined data reaches the host this soon. */
#define JOIN_MAX_HOLD_US 3000

static struct {
	int wait_us; /* 0: segments are not joined */
	uint64_t since_us;
	uint64_t last_frame_us;
	unsigned long long joined;
} joining;
static struct tcp_merge merge;

void host_join_segments(int wait_us) {
	joining.wait_us = wait_us;
}

unsigned long long host_segments_joined(void) {
	return joining.joined;
}

static void deliver_joined(void) {
	static uint8_t packet[TCP_MERGE_MAX_PACKET];
	int length = tcp_merge_take(&merge, packet);
	if (length && host)
		host_if_write(host, packet, length);
}

/* Spins until the radio has another frame or the held data has waited long
 * enough, and returns which: no timer is this fine. */
static int frame_before_delivery(void) {
	uint64_t quiet = joining.last_frame_us + (uint64_t) joining.wait_us;
	uint64_t latest = joining.since_us + JOIN_MAX_HOLD_US;
	uint64_t due = quiet < latest ? quiet : latest;
	for (;;) {
		if (clock_time_us() >= due)
			return 0;
		if (radio_client_has_frame(wlan.radio))
			return 1;
		__builtin_ia32_pause();
	}
}

/* How long a received frame waits before OWL sees it. The radio dates frames
 * with the clock that clock_time_us() reads. Per status period. */
static struct {
	unsigned long long n;
	long long sum, min, max;
} rx_delay;

static void note_rx_delay(const uint8_t *frame, int len) {
	uint64_t tsft = 0;
	long long d;
	/* The radio's own radiotap header: the time comes right after the first 8 bytes. */
	if (len < 16 || frame[0] != 0 || !(frame[4] & 1u))
		return;
	memcpy(&tsft, frame + 8, sizeof(tsft)); /* little-endian, like us */
	d = (long long) (clock_time_us() - tsft);
	if (!rx_delay.n || d < rx_delay.min)
		rx_delay.min = d;
	if (!rx_delay.n || d > rx_delay.max)
		rx_delay.max = d;
	rx_delay.sum += d;
	rx_delay.n++;
}

void rx_delay_take(unsigned long long *n, long long *mean, long long *min, long long *max) {
	*n = rx_delay.n;
	*mean = rx_delay.n ? rx_delay.sum / (long long) rx_delay.n : 0;
	*min = rx_delay.min;
	*max = rx_delay.max;
	memset(&rx_delay, 0, sizeof(rx_delay));
}

static void on_radio_disconnect(void) {
	ev_stop(ev_default_loop());
}

/* How long io_state_init waits for multidrop-radio (main.c -w). */
static unsigned connect_timeout_ms = 60000;
static const char *pipe_name = RL_PIPE_NAME; /* -p */

void radio_connect_timeout(unsigned ms) {
	connect_timeout_ms = ms;
}

void radio_pipe_name(const char *name) {
	pipe_name = name;
}

static void open_host_interface(struct io_state *state, const char *name) {
	struct in6_addr address;
	char error[128];
	rfc4291_addr(&state->if_ether_addr, &address);
	host = host_if_open(name, address.s6_addr, error, sizeof(error));
	if (!host) {
		log_warn("no host interface, AWDL data will be dropped: %s", error);
		return;
	}
	state->host_fd = host_if_fd(host);
	state->host_ifindex = (int) host_if_index(host);
	strncpy(state->host_ifname, name, sizeof(state->host_ifname) - 1);
}

int io_state_init(struct io_state *state, const char *wlan_name, const char *host_name,
		  const struct ether_addr *bssid_filter) {
	memset(state, 0, sizeof(*state));

	wlan.radio = radio_client_open(pipe_name, on_radio_disconnect, connect_timeout_ms);
	if (!wlan.radio)
		return -ENODEV;
	state->wlan_handle = &wlan;
	state->wlan_fd = radio_client_fd(wlan.radio);
	state->wlan_ifindex = 1;
	strncpy(state->wlan_ifname, wlan_name, sizeof(state->wlan_ifname) - 1);

	if (radio_client_set_bssid_filter(wlan.radio, bssid_filter->ether_addr_octet) < 0)
		return -EIO;
	/* The radio transmits from and ACKs one address, chosen when it started. */
	memcpy(state->if_ether_addr.ether_addr_octet, radio_client_address(wlan.radio), ETHER_ADDR_LEN);
	if (host_name[0])
		open_host_interface(state, host_name);
	return 0;
}

void io_state_free(struct io_state *state) {
	host_if_close(host);
	host = NULL;
	radio_client_close(wlan.radio);
	wlan.radio = NULL;
	state->wlan_handle = NULL;
}

int pcap_dispatch(pcap_t *handle, int count, pcap_handler callback, unsigned char *user) {
	(void) count;
	static uint8_t frame[RADIO_CLIENT_MAX_FRAME];
	int length = radio_client_pop(handle->radio, frame);
	if (length == 0 && merge.length) {
		/* The queue is empty, but the rest of an aggregate may still be
		 * on its way from the radio. */
		if (frame_before_delivery())
			length = radio_client_pop(handle->radio, frame);
		else
			deliver_joined();
	}
	if (length == 0)
		return 0;
	joining.last_frame_us = clock_time_us();
	note_rx_delay(frame, length);
	length = frame_fixup_received(frame, length);
	static uint8_t announced[SERVICE_BRIDGE_MAX_PACKET];
	int announced_len = service_bridge_packet(frame, length, announced);
	if (announced_len && host)
		host_if_write(host, announced, announced_len);
	struct pcap_pkthdr header = {.caplen = (uint32_t) length, .len = (uint32_t) length};
	callback(user, &header, frame);
	return 1;
}

int wlan_send(const struct io_state *state, const uint8_t *buf, int len) {
	static uint8_t frame[RADIO_CLIENT_MAX_FRAME];
	if (!state || !state->wlan_handle || len < 0 || len > (int) sizeof(frame))
		return -EINVAL;
	memcpy(frame, buf, (size_t) len);
	len = frame_fixup_sent(frame, len, sizeof(frame));
	return radio_client_tx(state->wlan_handle->radio, frame, (uint32_t) len);
}

int host_send(const struct io_state *state, const uint8_t *buf, int len) {
	(void) state;
	int packet_len = 0;
	const uint8_t *packet = host_frame_ip6(buf, len, &packet_len);
	if (!host || !packet)
		return 0;
	if (joining.wait_us) {
		int continued = merge.length != 0;
		if (!tcp_merge_offer(&merge, packet, packet_len)) {
			/* What is held was received first and goes first. */
			deliver_joined();
			continued = 0;
			if (!tcp_merge_offer(&merge, packet, packet_len))
				return host_if_write(host, packet, packet_len) < 0 ? -ENOBUFS : 0;
		}
		if (continued)
			joining.joined++;
		else
			joining.since_us = clock_time_us();
		if (merge.closed)
			deliver_joined();
		return 0;
	}
	return host_if_write(host, packet, packet_len) < 0 ? -ENOBUFS : 0;
}

int host_recv(const struct io_state *state, uint8_t *buf, int *len) {
	static uint8_t packet[HOST_IF_MAX_PACKET];
	if (!host)
		return -EWOULDBLOCK;
	/* Skip what AWDL cannot carry instead of reporting it: the read event
	 * fires again only once the adapter's queue has been seen empty. */
	for (;;) {
		int packet_len = host_if_read(host, packet);
		if (packet_len == 0)
			return -EWOULDBLOCK;
		int frame_len = host_frame_from_ip6(
			packet, packet_len, state->if_ether_addr.ether_addr_octet, buf, *len);
		if (frame_len > 0) {
			*len = frame_len;
			return 0;
		}
	}
}
