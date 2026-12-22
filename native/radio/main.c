/* SPDX-License-Identifier: GPL-3.0-or-later */
/* multidrop-radio: makes a Wi-Fi card the radio for AirDrop. */
#ifdef _WIN32
#define _CRT_RAND_S
#define WIN32_LEAN_AND_MEAN
#include <windows.h>
#else
#define _GNU_SOURCE
#include <signal.h>
#include <sys/random.h>
#endif
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "log.h"
#include "machine.h"
#include "radio_link.h"
#include "serve.h"

static const struct radio_backend *const backends[] = {&backend_mt7921, &backend_mt7925, &backend_loopback};
#define BACKENDS (sizeof(backends) / sizeof(backends[0]))

static const char usage[] =
    "multidrop-radio serve --card <mt7921|mt7925|loopback> --channel <n> [options]\n"
    "                                mt7921 is also for MT7922 and MT7920, with their firmware\n"
    "  --patch <file> --ram <file>   the card's firmware (not for loopback)\n"
    "  --country <XX>                whose radio rules apply (default: the strictest)\n"
    "  --mac <aa:bb:cc:dd:ee:ff>     address on the air (default: a random one)\n"
    "  --data-rate <Mb/s>            6 9 12 18 24 36 48 54, for data to one device\n"
    "  --max-seconds <n>             end after this time (default 600)\n"
    "  --wait-client <n>             seconds until the client has to be there (default 60)\n"
    "  --name <name>                 where the client connects\n"
    "  --everything                  pass on every frame, not only AWDL's\n"
    "  --device <0000:00:00.0>       Linux: the card, bound to vfio-pci\n"
    "  --air <port>:<port>[@<IPv4>]  loopback: connect two of them over UDP\n"
    "multidrop-radio memory          can this program get the memory a card needs?\n";

#define NOT_ALLOWED 3 /* exit code; the service then tries another channel */

static volatile int stop_requested;

#ifdef _WIN32
static BOOL WINAPI on_stop(DWORD what) {
    (void)what;
    stop_requested = 1;
    Sleep(5000); /* returning ends the process; the main thread is faster */
    return TRUE;
}
static void catch_stop(void) { SetConsoleCtrlHandler(on_stop, TRUE); }
static int random_bytes(uint8_t *p, size_t n) {
    unsigned v;
    while (n--) {
        if (rand_s(&v) != 0) return -1;
        *p++ = (uint8_t)(v >> 8);
    }
    return 0;
}
#else
static void on_stop(int signal) {
    (void)signal;
    stop_requested = 1;
}
static void catch_stop(void) {
    signal(SIGINT, on_stop);
    signal(SIGTERM, on_stop);
}
static int random_bytes(uint8_t *p, size_t n) { return getrandom(p, n, 0) == (ssize_t)n ? 0 : -1; }
#endif

static uint8_t *read_file(const char *path, size_t *size) {
    FILE *f = path ? fopen(path, "rb") : NULL;
    uint8_t *data = NULL;
    long n = -1;
    if (!f) return NULL;
    if (fseek(f, 0, SEEK_END) == 0) n = ftell(f);
    if (n > 0 && n <= 16L << 20 && fseek(f, 0, SEEK_SET) == 0) data = malloc((size_t)n);
    if (data && fread(data, 1, (size_t)n, f) != (size_t)n) {
        free(data);
        data = NULL;
    }
    fclose(f);
    *size = data ? (size_t)n : 0;
    return data;
}

static int parse_mac(const char *text, uint8_t mac[6]) {
    unsigned v[6];
    char end;
    if (sscanf(text, "%2x:%2x:%2x:%2x:%2x:%2x%c", &v[0], &v[1], &v[2], &v[3], &v[4], &v[5], &end) != 6) return -1;
    for (int i = 0; i < 6; i++) mac[i] = (uint8_t)v[i];
    return (mac[0] & 1u) || !(v[0] | v[1] | v[2] | v[3] | v[4] | v[5]) ? -1 : 0;
}

/* Whole number between `least` and `most`, or -1. */
static long number(const char *text, long least, long most) {
    char *end;
    long v = strtol(text, &end, 10);
    return *text && !*end && v >= least && v <= most ? v : -1;
}

static int memory(void) {
    char error[200] = "";
    uint32_t pages = 0;
    struct machine *m;
    for (size_t i = 0; i < BACKENDS; i++)
        if (backends[i]->pages > pages) pages = backends[i]->pages;
    m = machine_open(pages, error, sizeof(error));
    if (!m) {
        log_line("%s", error);
        return 1;
    }
    {
        struct mt_hal *hal = machine_hal(m);
        uint32_t neighbours = 0;
        int ok = 1;
        for (uint32_t i = 0; i < pages; i++) {
            hal->dma_virt[i * 4096u] = (uint8_t)i;
            ok &= hal->dma_page_bus[i] != 0 && !(hal->dma_page_bus[i] & 4095u);
            neighbours += i && hal->dma_page_bus[i] == hal->dma_page_bus[i - 1] + 4096u;
        }
        for (uint32_t i = 0; i < pages; i++) ok &= hal->dma_virt[i * 4096u] == (uint8_t)i;
        log_line("%u pages below 4 GiB, %u of them next to the one before: %s", pages, neighbours, ok ? "ok" : "unusable");
        machine_close(m);
        return !ok;
    }
}

int main(int argc, char **argv) {
    struct radio_setup setup;
    struct serve_options options = {600, 60, 0, 0};
    const struct radio_backend *radio = NULL;
    const char *patch = NULL, *ram = NULL, *name = RL_PIPE_NAME, *device = NULL;
    uint8_t *patch_data = NULL, *ram_data = NULL;
    struct machine *machine = NULL;
    struct link *link = NULL;
    char error[200] = "";
    int code = 1;

    if (argc == 2 && strcmp(argv[1], "memory") == 0) return memory();
    memset(&setup, 0, sizeof(setup));
    memcpy(setup.country, "00", 3);
    setup.max_half_dbm = 28; /* 14 dBm: enough for a room, and safe without the maker's antenna data */
    if (argc < 2 || strcmp(argv[1], "serve") != 0 || random_bytes(setup.mac, 6) != 0) goto usage;
    setup.mac[0] = (uint8_t)((setup.mac[0] | 2u) & 0xfeu); /* made up, one device */
    for (int i = 2; i < argc; i++) {
        const char *key = argv[i], *value;
        long n;
        if (strcmp(key, "--everything") == 0) {
            options.everything = 1;
            continue;
        }
        if (++i >= argc) goto usage;
        value = argv[i];
        if (strcmp(key, "--card") == 0) {
            for (size_t k = 0; k < BACKENDS; k++)
                if (strcmp(value, backends[k]->name) == 0) radio = backends[k];
            if (!radio) goto usage;
        } else if (strcmp(key, "--patch") == 0) patch = value;
        else if (strcmp(key, "--ram") == 0) ram = value;
        else if (strcmp(key, "--name") == 0) name = value;
        else if (strcmp(key, "--device") == 0) device = value;
        else if (strcmp(key, "--air") == 0) setup.air = value;
        else if (strcmp(key, "--mac") == 0) {
            if (parse_mac(value, setup.mac) != 0) goto usage;
        } else if (strcmp(key, "--country") == 0) {
            if (strlen(value) != 2 || value[0] < 'A' || value[0] > 'Z' || value[1] < 'A' || value[1] > 'Z') goto usage;
            memcpy(setup.country, value, 3);
        } else if (strcmp(key, "--channel") == 0) {
            if ((n = number(value, 1, 177)) < 0) goto usage;
            setup.channel = (uint8_t)n;
        } else if (strcmp(key, "--data-rate") == 0) {
            static const uint8_t rates[] = {6, 9, 12, 18, 24, 36, 48, 54};
            n = number(value, 6, 54);
            if (n < 0 || !memchr(rates, (int)n, sizeof(rates))) goto usage;
            options.data_rate_500k = (uint8_t)(2 * n);
        } else if (strcmp(key, "--max-seconds") == 0) {
            if ((n = number(value, 1, 86400)) < 0) goto usage;
            options.max_seconds = (uint32_t)n;
        } else if (strcmp(key, "--wait-client") == 0) {
            if ((n = number(value, 1, 300)) < 0) goto usage;
            options.wait_seconds = (uint32_t)n;
        } else goto usage;
    }
    if (!radio || !setup.channel || (radio->pages && (!patch || !ram))) goto usage;
    if (!radio->may_send(setup.channel)) {
        log_line("sending is not allowed on channel %u", setup.channel);
        return NOT_ALLOWED;
    }
    catch_stop();

    /* The name first: if a second one is started by mistake, it never gets
     * as far as the card. */
    link = link_open(name, radio->pages == 0, error, sizeof(error));
    if (!link) {
        log_line("%s", error);
        return 1;
    }
    if (radio->pages) {
        struct stop_op stop[STOP_LIST_MAX];
        patch_data = read_file(patch, &setup.patch_len);
        ram_data = read_file(ram, &setup.ram_len);
        setup.patch = patch_data;
        setup.ram = ram_data;
        if (!patch_data || !ram_data) {
            log_line("cannot read %s", patch_data ? ram : patch);
            goto out;
        }
        machine = machine_open(radio->pages, error, sizeof(error));
        if (!machine || machine_attach(machine, device, radio->bar_bytes, stop, radio->stop_list(stop, STOP_LIST_MAX),
                                       error, sizeof(error)) != 0) {
            log_line("%s", error);
            goto out;
        }
        setup.hal = machine_hal(machine);
    }
    log_line("starting the radio: %s, channel %u, country %s", radio->name, setup.channel, setup.country);
    if (radio->start(&setup) != RADIO_OK) {
        log_line("%s", radio->error());
    } else if (!radio->may_send(radio->channel())) {
        log_line("the rules of %s do not allow sending on channel %u", setup.country, setup.channel);
        code = NOT_ALLOWED;
    } else {
        log_line("the radio is up, waiting for the client");
        code = serve(link, radio, setup.mac, &options, &stop_requested);
    }
    radio->stop();
out:
    machine_close(machine);
    link_close(link);
    free(patch_data);
    free(ram_data);
    log_line("end");
    return code;
usage:
    fputs(usage, stderr);
    return 2;
}
