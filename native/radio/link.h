/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Where the radio's one client connects: a message pipe on Windows, a
 * SOCK_SEQPACKET socket elsewhere (for the tests). Whole messages only. */
#ifndef MULTIDROP_LINK_H
#define MULTIDROP_LINK_H

#include <stddef.h>
#include <stdint.h>

struct link;

enum { LINK_NONE = 0, LINK_ONE = 1, LINK_GONE = -1, LINK_TOO_LONG = -2 };

/* Fails if somebody else already serves this name. `everyone`: also people
 * who are not administrators, for a radio without hardware. */
struct link *link_open(const char *name, int everyone, char *error, size_t error_len);
int link_wait(struct link *, uint32_t milliseconds); /* LINK_ONE = connected */
int link_receive(struct link *, uint8_t *message, size_t capacity, size_t *length);
/* Copies the message. LINK_ONE = taken, LINK_NONE = the one before is still on its way. */
int link_send(struct link *, const uint8_t *message, size_t length);
int link_idle(struct link *); /* everything sent? */
void link_close(struct link *);

#endif
