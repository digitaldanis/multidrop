/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef MULTIDROP_SERVE_H
#define MULTIDROP_SERVE_H

#include "backend.h"
#include "link.h"

struct serve_options {
    uint32_t max_seconds, wait_seconds;
    uint8_t data_rate_500k;     /* for unicast data; 0 = what the client asks for */
    int everything;             /* forward all frames, not only AWDL's */
};

/* Serves one client over `link` with a radio that is already up, until the
 * client goes, falls silent, the time is up, or `stop_requested` turns true.
 * Returns the program's exit code: 0, or 1 after an error. */
int serve(struct link *link, const struct radio_backend *radio, const uint8_t mac[6],
          const struct serve_options *options, const volatile int *stop_requested);

#endif
