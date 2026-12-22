/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Shared between io.c, netutils.c and main.c. */
#pragma once

struct radio_client;

/* The radio connection opened by io_state_init; NULL before and after. */
struct radio_client *radio_connection(void);

/* Joins the TCP segments of a burst into one packet for the host, waiting
 * `wait_us` after each frame for the next: see tcp_merge.h. 0 turns it off. */
void host_join_segments(int wait_us);
/* How many segments have gone to the host inside another one's packet. */
unsigned long long host_segments_joined(void);

/* How late frames were processed since the last call, in microseconds. */
void rx_delay_take(unsigned long long *n, long long *mean, long long *min, long long *max);

/* How long io_state_init waits for multidrop-radio to accept the connection. */
void radio_connect_timeout(unsigned ms);
/* Where the radio serves; `name` is kept, not copied. */
void radio_pipe_name(const char *name);
