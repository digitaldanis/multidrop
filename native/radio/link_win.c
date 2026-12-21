/* SPDX-License-Identifier: GPL-3.0-or-later */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <sddl.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "link.h"
#include "radio_link.h"

struct link {
    HANDLE pipe;
    OVERLAPPED in, out;
    int reading, writing;
    uint8_t received[RL_MAX_MESSAGE], sending[RL_MAX_MESSAGE];
};

struct link *link_open(const char *name, int everyone, char *error, size_t error_len) {
    SECURITY_ATTRIBUTES access = {sizeof(access), NULL, FALSE};
    struct link *l = calloc(1, sizeof(*l));
    if (!l) return NULL;
    l->pipe = INVALID_HANDLE_VALUE;
    l->in.hEvent = CreateEventA(NULL, TRUE, FALSE, NULL);
    l->out.hEvent = CreateEventA(NULL, TRUE, FALSE, NULL);
    /* System and administrators; signed-in users only where asked for. */
    if (l->in.hEvent && l->out.hEvent &&
        ConvertStringSecurityDescriptorToSecurityDescriptorA(
            everyone ? "D:P(A;;GA;;;SY)(A;;GA;;;BA)(A;;GA;;;IU)" : "D:P(A;;GA;;;SY)(A;;GA;;;BA)",
            SDDL_REVISION_1, &access.lpSecurityDescriptor, NULL)) {
        l->pipe = CreateNamedPipeA(name, PIPE_ACCESS_DUPLEX | FILE_FLAG_OVERLAPPED | FILE_FLAG_FIRST_PIPE_INSTANCE,
                                   PIPE_TYPE_MESSAGE | PIPE_READMODE_MESSAGE | PIPE_WAIT | PIPE_REJECT_REMOTE_CLIENTS,
                                   1, 1u << 20, 1u << 16, 0, &access);
        LocalFree(access.lpSecurityDescriptor);
    }
    if (l->pipe == INVALID_HANDLE_VALUE) {
        snprintf(error, error_len, "cannot open %s (Windows error %lu); is another radio running?", name, GetLastError());
        link_close(l);
        return NULL;
    }
    return l;
}

int link_wait(struct link *l, uint32_t milliseconds) {
    DWORD n;
    ResetEvent(l->in.hEvent);
    if (ConnectNamedPipe(l->pipe, &l->in)) return LINK_ONE;
    if (GetLastError() == ERROR_PIPE_CONNECTED) return LINK_ONE;
    if (GetLastError() != ERROR_IO_PENDING) return LINK_GONE;
    if (WaitForSingleObject(l->in.hEvent, milliseconds) == WAIT_OBJECT_0)
        return GetOverlappedResult(l->pipe, &l->in, &n, FALSE) ? LINK_ONE : LINK_GONE;
    CancelIo(l->pipe);
    GetOverlappedResult(l->pipe, &l->in, &n, TRUE); /* `in` is ours again only now */
    return LINK_NONE;
}

int link_receive(struct link *l, uint8_t *message, size_t capacity, size_t *length) {
    DWORD n = 0, problem = ERROR_SUCCESS;
    if (!l->reading) {
        ResetEvent(l->in.hEvent);
        if (!ReadFile(l->pipe, l->received, sizeof(l->received), &n, &l->in)) problem = GetLastError();
        if (problem == ERROR_IO_PENDING || problem == ERROR_SUCCESS) l->reading = 1;
        else return problem == ERROR_MORE_DATA ? LINK_TOO_LONG : LINK_GONE;
    }
    if (!GetOverlappedResult(l->pipe, &l->in, &n, FALSE)) {
        problem = GetLastError();
        if (problem == ERROR_IO_INCOMPLETE) return LINK_NONE;
        l->reading = 0;
        return problem == ERROR_MORE_DATA ? LINK_TOO_LONG : LINK_GONE;
    }
    l->reading = 0;
    if (n > capacity) return LINK_TOO_LONG;
    memcpy(message, l->received, n);
    *length = n;
    return LINK_ONE;
}

int link_idle(struct link *l) {
    DWORD n;
    if (!l->writing) return LINK_ONE;
    if (GetOverlappedResult(l->pipe, &l->out, &n, FALSE)) {
        l->writing = 0;
        return LINK_ONE;
    }
    if (GetLastError() == ERROR_IO_INCOMPLETE) return LINK_NONE;
    l->writing = 0;
    return LINK_GONE;
}

int link_send(struct link *l, const uint8_t *message, size_t length) {
    int idle = link_idle(l);
    DWORD n;
    if (idle != LINK_ONE) return idle;
    if (length > sizeof(l->sending)) return LINK_TOO_LONG;
    memcpy(l->sending, message, length);
    ResetEvent(l->out.hEvent);
    if (WriteFile(l->pipe, l->sending, (DWORD)length, &n, &l->out)) return LINK_ONE;
    if (GetLastError() != ERROR_IO_PENDING) return LINK_GONE;
    l->writing = 1;
    return LINK_ONE;
}

void link_close(struct link *l) {
    DWORD n;
    if (!l) return;
    if (l->pipe != INVALID_HANDLE_VALUE) {
        if (l->reading || l->writing) CancelIo(l->pipe);
        if (l->reading) GetOverlappedResult(l->pipe, &l->in, &n, TRUE);
        if (l->writing) GetOverlappedResult(l->pipe, &l->out, &n, TRUE);
        DisconnectNamedPipe(l->pipe);
        CloseHandle(l->pipe);
    }
    if (l->in.hEvent) CloseHandle(l->in.hEvent);
    if (l->out.hEvent) CloseHandle(l->out.hEvent);
    free(l);
}
