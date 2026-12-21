/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef MULTIDROP_LOG_H
#define MULTIDROP_LOG_H

#include <stdint.h>

/* One line on standard output, with the time in front, written out at once:
 * whoever started the program keeps it as the log file. */
#if defined(__GNUC__)
__attribute__((format(printf, 1, 2)))
#endif
void log_line(const char *format, ...);

/* A clock that never goes back, and waits. Waits below 2 ms spin: the system
 * timer is far too coarse for the radio's schedule. */
uint64_t clock_us(void);
void wait_us(uint32_t us);

#endif
