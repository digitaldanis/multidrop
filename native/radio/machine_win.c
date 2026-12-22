/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Memory: AllocateUserPhysicalPages() gives locked pages and their physical
 * numbers. It has no way to ask for low or adjoining ones, so we take what we
 * get until enough lie below 4 GiB (the cards take 32-bit addresses), give the
 * rest back and map the pages in any order; the chip code copes with that.
 * Adjoining low memory runs out minutes after the PC has started, single low
 * pages do not. Needs SeLockMemoryPrivilege, which the system account has.
 *
 * Based on hal_win.c of mtdrop (GPL-3.0-or-later), see ../README.md. */
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#include <winioctl.h>
#include <cfgmgr32.h>
#include <initguid.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "../driver/multidrop_card_ioctl.h"
#include "log.h"
#include "machine.h"

#define PAGE 4096u
#define FRAME_AT_4_GIB (0x100000000ull / PAGE)
#define ROUND 16384u                /* 64 MiB at a time */

struct machine {
    struct mt_hal hal;
    HANDLE card;
    uint32_t pages;
    ULONG_PTR *frames;
    uint32_t *bus;
    void *view;
    int io_failed;
};

static void say(char *error, size_t len, const char *text, DWORD code) {
    if (code) snprintf(error, len, "%s (Windows error %lu)", text, code);
    else snprintf(error, len, "%s", text);
}

static int may_lock_memory(void) {
    TOKEN_PRIVILEGES want = {1, {{{0, 0}, SE_PRIVILEGE_ENABLED}}};
    HANDLE token;
    int ok;
    if (!OpenProcessToken(GetCurrentProcess(), TOKEN_ADJUST_PRIVILEGES | TOKEN_QUERY, &token)) return 0;
    ok = LookupPrivilegeValueW(NULL, L"SeLockMemoryPrivilege", &want.Privileges[0].Luid) &&
         AdjustTokenPrivileges(token, FALSE, &want, 0, NULL, NULL) && GetLastError() == ERROR_SUCCESS;
    CloseHandle(token);
    return ok;
}

/* How many more pages may we hold for a moment? A quarter of what is free now
 * and at least 1 GiB stay for everybody else. */
static uint64_t pages_to_try(void) {
    MEMORYSTATUSEX now = {.dwLength = sizeof(now)};
    uint64_t rest = 1ull << 30;
    if (!GlobalMemoryStatusEx(&now)) return 0;
    if (now.ullAvailPhys / 4 > rest) rest = now.ullAvailPhys / 4;
    return now.ullAvailPhys > rest ? (now.ullAvailPhys - rest) / PAGE : 0;
}

/* Windows likes to give away high pages first, so on a computer with much free
 * memory this may hold most of it for a second or two. */
static uint32_t collect_low_pages(ULONG_PTR *frames, uint32_t wanted) {
    struct round {
        struct round *before;
        ULONG_PTR count, frame[ROUND];
    } *rounds = NULL;
    uint64_t limit = pages_to_try(), seen = 0, begun = clock_us();
    uint32_t have = 0;
    /* Keep the high pages until the end, or Windows hands out the same again. */
    while (have < wanted && seen < limit) {
        struct round *r = malloc(sizeof(*r));
        if (!r) break;
        r->count = ROUND;
        if (!AllocateUserPhysicalPages(GetCurrentProcess(), &r->count, r->frame) || !r->count) {
            free(r);
            break;
        }
        r->before = rounds;
        rounds = r;
        seen += r->count;
        for (ULONG_PTR i = 0; i < r->count && have < wanted; i++) {
            if (!r->frame[i] || r->frame[i] >= FRAME_AT_4_GIB) continue;
            frames[have++] = r->frame[i];
            r->frame[i] = 0;
        }
    }
    while (rounds) {
        struct round *r = rounds;
        ULONG_PTR rest = 0;
        for (ULONG_PTR i = 0; i < r->count; i++)
            if (r->frame[i]) r->frame[rest++] = r->frame[i];
        if (rest) FreeUserPhysicalPages(GetCurrentProcess(), &rest, r->frame);
        rounds = r->before;
        free(r);
    }
    log_line("memory: %u of %u pages below 4 GiB, looked at %llu MiB of at most %llu in %llu ms", have, wanted,
             (unsigned long long)(seen * PAGE >> 20), (unsigned long long)(limit * PAGE >> 20),
             (unsigned long long)((clock_us() - begun) / 1000));
    return have;
}

/* ---- registers ---- */

static int operate(struct machine *m, CARD_OP *op) {
    DWORD got = 0;
    if (!m->io_failed && m->card != INVALID_HANDLE_VALUE &&
        DeviceIoControl(m->card, IOCTL_CARD_BATCH, op, sizeof(*op), op, sizeof(*op), &got, NULL) && got == sizeof(*op))
        return 1;
    if (!m->io_failed) log_line("the driver does not answer any more (Windows error %lu)", GetLastError());
    m->io_failed = 1; /* the card was pulled away: no use asking a thousand times more */
    return 0;
}

static uint32_t read_register(void *context, uint32_t offset) {
    CARD_OP op = {offset, 0, 4, CARD_READ, 0};
    return operate(context, &op) ? op.value : 0xffffffffu; /* what a dead card reads as */
}

static void write_register(void *context, uint32_t offset, uint32_t value) {
    CARD_OP op = {offset, value, 4, CARD_WRITE, 0};
    (void)operate(context, &op);
}

static void hal_wait(void *context, uint32_t us) {
    (void)context;
    wait_us(us);
}
static uint64_t hal_clock(void *context) {
    (void)context;
    return clock_us();
}
static void hal_log(void *context, enum mt_log_level level, const char *text) {
    (void)context;
    if (level < MT_LOG_DEBUG) log_line("card: %s", text);
}

/* ---- */

struct machine *machine_open(uint32_t pages, char *error, size_t error_len) {
    struct machine *m = calloc(1, sizeof(*m));
    uint32_t have;
    if (!m) return NULL;
    m->card = INVALID_HANDLE_VALUE;
    m->frames = calloc(pages, sizeof(*m->frames));
    m->bus = calloc(pages, sizeof(*m->bus));
    if (!m->frames || !m->bus || !may_lock_memory()) {
        say(error, error_len, "this program may not lock memory; it has to run as the system account", GetLastError());
        machine_close(m);
        return NULL;
    }
    have = collect_low_pages(m->frames, pages);
    m->pages = have;
    if (have < pages) {
        say(error, error_len, "not enough free memory for the radio; close some large programs", GetLastError());
        machine_close(m);
        return NULL;
    }
    m->view = VirtualAlloc(NULL, (SIZE_T)pages * PAGE, MEM_RESERVE | MEM_PHYSICAL, PAGE_READWRITE);
    if (!m->view || !MapUserPhysicalPages(m->view, pages, m->frames)) {
        say(error, error_len, "cannot map the radio's memory", GetLastError());
        machine_close(m);
        return NULL;
    }
    memset(m->view, 0, (size_t)pages * PAGE);
    for (uint32_t i = 0; i < pages; i++) m->bus[i] = (uint32_t)((uint64_t)m->frames[i] * PAGE);
    m->hal.ctx = m;
    m->hal.rr = read_register;
    m->hal.wr = write_register;
    m->hal.sleep_us = hal_wait;
    m->hal.now_us = hal_clock;
    m->hal.log = hal_log;
    m->hal.dma_virt = m->view;
    m->hal.dma_page_bus = m->bus;
    m->hal.dma_len = pages * PAGE;
    return m;
}

static HANDLE open_card(DWORD *problem) {
    GUID guid = GUID_DEVINTERFACE_MULTIDROP_CARD;
    HANDLE h = INVALID_HANDLE_VALUE;
    ULONG length = 0;
    WCHAR *list;
    *problem = ERROR_FILE_NOT_FOUND;
    if (CM_Get_Device_Interface_List_SizeW(&length, &guid, NULL, CM_GET_DEVICE_INTERFACE_LIST_PRESENT) != CR_SUCCESS ||
        length <= 1 || !(list = calloc(length, sizeof(*list))))
        return h;
    if (CM_Get_Device_Interface_ListW(&guid, NULL, list, length, CM_GET_DEVICE_INTERFACE_LIST_PRESENT) == CR_SUCCESS &&
        list[0]) {
        h = CreateFileW(list, GENERIC_READ | GENERIC_WRITE, 0, NULL, OPEN_EXISTING, 0, NULL);
        *problem = GetLastError();
    }
    free(list);
    return h;
}

int machine_attach(struct machine *m, const char *where, uint32_t bar_bytes, const struct stop_op *stop, size_t count,
                   char *error, size_t error_len) {
    CARD_OP ops[CARD_MAX_CLOSE_OPS];
    CARD_INFO info;
    DWORD got = 0, problem = 0;
    (void)where;
    if (!count || count > CARD_MAX_CLOSE_OPS) {
        say(error, error_len, "no usable stop list", 0);
        return -1;
    }
    /* Right after the driver was switched the card takes a moment to appear. */
    for (int tries = 0; tries < 100; tries++) {
        m->card = open_card(&problem);
        if (m->card != INVALID_HANDLE_VALUE) break;
        wait_us(100000);
    }
    if (m->card == INVALID_HANDLE_VALUE) {
        say(error, error_len, "the card is not on MultiDrop's driver", problem);
        return -1;
    }
    if (!DeviceIoControl(m->card, IOCTL_CARD_INFO, NULL, 0, &info, sizeof(info), &got, NULL) || got != sizeof(info) ||
        info.version != CARD_DRIVER_VERSION || info.bar_len < bar_bytes) {
        say(error, error_len, "the driver does not fit this card or this version", GetLastError());
        return -1;
    }
    memset(ops, 0, sizeof(ops));
    for (size_t i = 0; i < count; i++) {
        ops[i].kind = stop[i].kind; /* same numbers */
        ops[i].width = 4;
        ops[i].offset = stop[i].offset;
        ops[i].value = stop[i].value;
    }
    if (!DeviceIoControl(m->card, IOCTL_CARD_SET_CLOSE_OPS, ops, (DWORD)(count * sizeof(ops[0])), NULL, 0, &got, NULL)) {
        say(error, error_len, "the driver did not take the stop list", GetLastError());
        return -1;
    }
    return 0;
}

struct mt_hal *machine_hal(struct machine *m) { return &m->hal; }

void machine_close(struct machine *m) {
    ULONG_PTR n;
    if (!m) return;
    if (m->card != INVALID_HANDLE_VALUE) CloseHandle(m->card);
    if (m->view) {
        MapUserPhysicalPages(m->view, m->pages, NULL);
        VirtualFree(m->view, 0, MEM_RELEASE);
    }
    n = m->pages;
    if (n) FreeUserPhysicalPages(GetCurrentProcess(), &n, m->frames);
    free(m->frames);
    free(m->bus);
    free(m);
}
