/* SPDX-License-Identifier: GPL-3.0-or-later */
/* Linux: the card through VFIO, for trying the chip code on real hardware.
 * The card has to be bound to vfio-pci first. Its memory is handed out like on
 * Windows: single pages in no particular order. */
#define _GNU_SOURCE
#include <errno.h>
#include <fcntl.h>
#include <linux/vfio.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <unistd.h>

#include "log.h"
#include "machine.h"

#define PAGE 4096u
#define FIRST_ADDRESS 0x40000000u

struct machine {
    struct mt_hal hal;
    int container, group, device;
    uint32_t pages, bar_bytes;
    uint32_t *bus;
    uint8_t *view;
    volatile uint32_t *bar;
    struct stop_op stop[STOP_LIST_MAX];
    size_t stop_count;
};

static uint32_t read_register(void *context, uint32_t offset) {
    struct machine *m = context;
    return m->bar && offset + 4u <= m->bar_bytes ? m->bar[offset / 4u] : 0xffffffffu;
}
static void write_register(void *context, uint32_t offset, uint32_t value) {
    struct machine *m = context;
    if (m->bar && offset + 4u <= m->bar_bytes) m->bar[offset / 4u] = value;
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

struct machine *machine_open(uint32_t pages, char *error, size_t error_len) {
    struct machine *m = calloc(1, sizeof(*m));
    if (!m) return NULL;
    m->container = m->group = m->device = -1;
    m->pages = pages;
    m->bus = calloc(pages, sizeof(*m->bus));
    m->view = mmap(NULL, (size_t)pages * PAGE, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS | MAP_POPULATE, -1, 0);
    if (!m->bus || m->view == MAP_FAILED) {
        snprintf(error, error_len, "no memory");
        if (m->view == MAP_FAILED) m->view = NULL;
        machine_close(m);
        return NULL;
    }
    /* 7 has no factor in common with any page count used here, or it would
     * give two pages the same address: checked below. */
    for (uint32_t i = 0; i < pages; i++) m->bus[i] = FIRST_ADDRESS + (i * 7u % pages) * 3u * PAGE;
    if (pages % 7u == 0) {
        snprintf(error, error_len, "page count %u", pages);
        machine_close(m);
        return NULL;
    }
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

static int fail(char *error, size_t len, const char *what) {
    snprintf(error, len, "%s: %s", what, strerror(errno));
    return -1;
}

int machine_attach(struct machine *m, const char *where, uint32_t bar_bytes, const struct stop_op *stop, size_t count,
                   char *error, size_t error_len) {
    struct vfio_group_status status = {.argsz = sizeof(status)};
    struct vfio_region_info region = {.argsz = sizeof(region), .index = VFIO_PCI_BAR0_REGION_INDEX};
    struct vfio_region_info config = {.argsz = sizeof(config), .index = VFIO_PCI_CONFIG_REGION_INDEX};
    char path[96], link[256];
    uint16_t command;
    ssize_t n;
    if (!where || !count || count > STOP_LIST_MAX) {
        snprintf(error, error_len, "--device with the card's PCI address is missing");
        return -1;
    }
    snprintf(path, sizeof(path), "/sys/bus/pci/devices/%s/iommu_group", where);
    n = readlink(path, link, sizeof(link) - 1);
    if (n <= 0) return fail(error, error_len, path);
    link[n] = 0;
    snprintf(path, sizeof(path), "/dev/vfio/%s", strrchr(link, '/') + 1);
    m->container = open("/dev/vfio/vfio", O_RDWR | O_CLOEXEC);
    m->group = open(path, O_RDWR | O_CLOEXEC);
    if (m->container < 0 || m->group < 0) return fail(error, error_len, path);
    if (ioctl(m->group, VFIO_GROUP_GET_STATUS, &status) != 0 || !(status.flags & VFIO_GROUP_FLAGS_VIABLE)) {
        snprintf(error, error_len, "not everything in the card's IOMMU group is on vfio-pci");
        return -1;
    }
    if (ioctl(m->group, VFIO_GROUP_SET_CONTAINER, &m->container) != 0 ||
        ioctl(m->container, VFIO_SET_IOMMU, VFIO_TYPE1_IOMMU) != 0)
        return fail(error, error_len, "IOMMU");
    for (uint32_t i = 0; i < m->pages; i++) {
        struct vfio_iommu_type1_dma_map map = {.argsz = sizeof(map),
            .flags = VFIO_DMA_MAP_FLAG_READ | VFIO_DMA_MAP_FLAG_WRITE,
            .vaddr = (uintptr_t)m->view + (uintptr_t)i * PAGE, .iova = m->bus[i], .size = PAGE};
        if (ioctl(m->container, VFIO_IOMMU_MAP_DMA, &map) != 0) return fail(error, error_len, "mapping memory");
    }
    m->device = ioctl(m->group, VFIO_GROUP_GET_DEVICE_FD, where);
    if (m->device < 0) return fail(error, error_len, "opening the card");
    if (ioctl(m->device, VFIO_DEVICE_GET_REGION_INFO, &region) != 0 || region.size < bar_bytes ||
        ioctl(m->device, VFIO_DEVICE_GET_REGION_INFO, &config) != 0) {
        snprintf(error, error_len, "the card's register window is too small");
        return -1;
    }
    m->bar = mmap(NULL, region.size, PROT_READ | PROT_WRITE, MAP_SHARED, m->device, (off_t)region.offset);
    if (m->bar == MAP_FAILED) {
        m->bar = NULL;
        return fail(error, error_len, "mapping the registers");
    }
    m->bar_bytes = (uint32_t)region.size;
    memcpy(m->stop, stop, count * sizeof(*stop));
    m->stop_count = count;
    if (pread(m->device, &command, 2, (off_t)config.offset + 4) != 2) return fail(error, error_len, "PCI command");
    command |= 0x6; /* memory, bus master */
    if (pwrite(m->device, &command, 2, (off_t)config.offset + 4) != 2) return fail(error, error_len, "PCI command");
    return 0;
}

struct mt_hal *machine_hal(struct machine *m) { return &m->hal; }

void machine_close(struct machine *m) {
    if (!m) return;
    for (size_t i = 0; m->bar && i < m->stop_count; i++) {
        const struct stop_op *op = &m->stop[i];
        uint32_t old = op->kind == STOP_SET || op->kind == STOP_CLEAR ? read_register(m, op->offset) : 0;
        if (op->kind == STOP_WAIT_MS) wait_us(op->value * 1000u);
        else write_register(m, op->offset, op->kind == STOP_SET ? old | op->value :
                                           op->kind == STOP_CLEAR ? old & ~op->value : op->value);
    }
    if (m->bar) munmap((void *)(uintptr_t)m->bar, m->bar_bytes);
    if (m->device >= 0) {
        (void)ioctl(m->device, VFIO_DEVICE_RESET);
        close(m->device);
    }
    if (m->group >= 0) close(m->group);
    if (m->container >= 0) close(m->container);
    if (m->view) munmap(m->view, (size_t)m->pages * PAGE);
    free(m->bus);
    free(m);
}
