/* SPDX-License-Identifier: GPL-3.0-or-later */
#define _GNU_SOURCE
#include <errno.h>
#include <poll.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <sys/un.h>
#include <unistd.h>

#include "link.h"

struct link {
    int door, client;
    char path[sizeof(((struct sockaddr_un *)0)->sun_path)];
};

struct link *link_open(const char *name, int everyone, char *error, size_t error_len) {
    struct sockaddr_un address = {.sun_family = AF_UNIX};
    struct link *l = calloc(1, sizeof(*l));
    if (!l) return NULL;
    l->client = -1;
    snprintf(address.sun_path, sizeof(address.sun_path), "%s", name);
    l->door = socket(AF_UNIX, SOCK_SEQPACKET | SOCK_CLOEXEC | SOCK_NONBLOCK, 0);
    if (l->door < 0 || bind(l->door, (struct sockaddr *)&address, sizeof(address)) != 0) {
        snprintf(error, error_len, "cannot open %s: %s", name, strerror(errno));
        link_close(l);
        return NULL;
    }
    snprintf(l->path, sizeof(l->path), "%s", name);
    if (chmod(name, everyone ? 0666 : 0600) != 0 || listen(l->door, 1) != 0) {
        snprintf(error, error_len, "cannot open %s: %s", name, strerror(errno));
        link_close(l);
        return NULL;
    }
    return l;
}

int link_wait(struct link *l, uint32_t milliseconds) {
    struct pollfd p = {l->door, POLLIN, 0};
    int r = poll(&p, 1, (int)milliseconds);
    if (r <= 0) return r == 0 ? LINK_NONE : LINK_GONE;
    l->client = accept4(l->door, NULL, NULL, SOCK_CLOEXEC | SOCK_NONBLOCK);
    return l->client >= 0 ? LINK_ONE : LINK_GONE;
}

int link_receive(struct link *l, uint8_t *message, size_t capacity, size_t *length) {
    ssize_t n = recv(l->client, message, capacity, MSG_TRUNC);
    if (n < 0) return errno == EAGAIN || errno == EINTR ? LINK_NONE : LINK_GONE;
    if (n == 0) return LINK_GONE;
    if ((size_t)n > capacity) return LINK_TOO_LONG;
    *length = (size_t)n;
    return LINK_ONE;
}

int link_send(struct link *l, const uint8_t *message, size_t length) {
    if (send(l->client, message, length, MSG_NOSIGNAL) == (ssize_t)length) return LINK_ONE;
    return errno == EAGAIN || errno == EINTR || errno == ENOBUFS ? LINK_NONE : LINK_GONE;
}

int link_idle(struct link *l) { return l->client >= 0 ? LINK_ONE : LINK_GONE; }

void link_close(struct link *l) {
    if (!l) return;
    if (l->client >= 0) close(l->client);
    if (l->door >= 0) close(l->door);
    if (l->path[0]) unlink(l->path);
    free(l);
}
