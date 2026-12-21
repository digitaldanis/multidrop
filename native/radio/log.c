/* SPDX-License-Identifier: GPL-3.0-or-later */
#ifndef _WIN32
#define _POSIX_C_SOURCE 200809L
#endif
#include "log.h"

#include <stdarg.h>
#include <stdio.h>

#ifdef _WIN32
#define WIN32_LEAN_AND_MEAN
#include <windows.h>

uint64_t clock_us(void) {
    static LARGE_INTEGER hz;
    LARGE_INTEGER now;
    if (!hz.QuadPart) QueryPerformanceFrequency(&hz);
    QueryPerformanceCounter(&now);
    return (uint64_t)(now.QuadPart / hz.QuadPart) * 1000000u +
           (uint64_t)(now.QuadPart % hz.QuadPart) * 1000000u / (uint64_t)hz.QuadPart;
}

void wait_us(uint32_t us) {
    if (us >= 2000) {
        Sleep(us / 1000);
        return;
    }
    for (uint64_t end = clock_us() + us; clock_us() < end;) YieldProcessor();
}

static void put_time(void) {
    SYSTEMTIME t;
    GetLocalTime(&t);
    printf("%02u:%02u:%02u.%03u ", t.wHour, t.wMinute, t.wSecond, t.wMilliseconds);
}
#else
#include <time.h>

uint64_t clock_us(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return (uint64_t)t.tv_sec * 1000000u + (uint64_t)t.tv_nsec / 1000u;
}

void wait_us(uint32_t us) {
    struct timespec t = {(time_t)(us / 1000000u), (long)(us % 1000000u) * 1000};
    nanosleep(&t, NULL);
}

static void put_time(void) {
    struct timespec now;
    struct tm t;
    clock_gettime(CLOCK_REALTIME, &now);
    localtime_r(&now.tv_sec, &t);
    printf("%02d:%02d:%02d.%03ld ", t.tm_hour, t.tm_min, t.tm_sec, now.tv_nsec / 1000000);
}
#endif

void log_line(const char *format, ...) {
    va_list args;
    put_time();
    va_start(args, format);
    vprintf(format, args);
    va_end(args);
    putchar('\n');
    fflush(stdout);
}
