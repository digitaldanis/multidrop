/* SPDX-License-Identifier: GPL-3.0-or-later */
/* A TUN device: bare IPv6 packets, as Wintun gives them on Windows. */
#include "../host_if.h"

#include <errno.h>
#include <fcntl.h>
#include <linux/if.h>
#include <linux/if_tun.h>
#include <linux/ipv6.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/socket.h>
#include <unistd.h>

/* OWL's limit: leaves room for the AWDL and 802.11 headers in one frame. */
#define HOST_MTU 1450

struct host_if {
	int fd;
	int index;
};

/* The address follows from the radio's; the kernel must not add its own. */
static int set_ip6(const char *name, const char *key, const char *value) {
	char path[128];
	snprintf(path, sizeof(path), "/proc/sys/net/ipv6/conf/%s/%s", name, key);
	FILE *f = fopen(path, "w");
	if (!f)
		return -1;
	int written = fputs(value, f) >= 0;
	return fclose(f) == 0 && written ? 0 : -1;
}

struct host_if *host_if_open(const char *name, const uint8_t address[16], char *error, size_t error_len) {
	struct host_if *host = calloc(1, sizeof(*host));
	struct ifreq request;
	struct in6_ifreq ip6;
	const char *what = "cannot create the adapter";
	int s = -1;
	if (!host)
		return NULL;
	host->fd = open("/dev/net/tun", O_RDWR | O_NONBLOCK | O_CLOEXEC);
	memset(&request, 0, sizeof(request));
	snprintf(request.ifr_name, sizeof(request.ifr_name), "%s", name);
	request.ifr_flags = IFF_TUN | IFF_NO_PI | IFF_TUN_EXCL;
	if (host->fd < 0 || ioctl(host->fd, TUNSETIFF, &request) != 0)
		goto fail;

	what = "cannot configure IPv6 on the adapter";
	s = socket(AF_INET6, SOCK_DGRAM | SOCK_CLOEXEC, 0);
	if (s < 0 || ioctl(s, SIOCGIFINDEX, &request) != 0)
		goto fail;
	host->index = request.ifr_ifindex;
	request.ifr_mtu = HOST_MTU;
	if (ioctl(s, SIOCSIFMTU, &request) != 0)
		goto fail;
	if (set_ip6(name, "addr_gen_mode", "1") != 0 || set_ip6(name, "accept_dad", "0") != 0)
		goto fail;
	request.ifr_flags = IFF_UP | IFF_NOARP | IFF_MULTICAST;
	if (ioctl(s, SIOCSIFFLAGS, &request) != 0)
		goto fail;
	memset(&ip6, 0, sizeof(ip6));
	memcpy(&ip6.ifr6_addr, address, 16);
	ip6.ifr6_prefixlen = 64;
	ip6.ifr6_ifindex = host->index;
	if (ioctl(s, SIOCSIFADDR, &ip6) != 0)
		goto fail;
	close(s);
	return host;
fail:
	snprintf(error, error_len, "%s: %s", what, strerror(errno));
	if (s >= 0)
		close(s);
	host_if_close(host);
	return NULL;
}

void host_if_close(struct host_if *host) {
	if (!host)
		return;
	if (host->fd >= 0)
		close(host->fd); /* the device goes with it */
	free(host);
}

int host_if_fd(const struct host_if *host) {
	return host->fd;
}

unsigned long host_if_index(const struct host_if *host) {
	return (unsigned long) host->index;
}

int host_if_read(struct host_if *host, uint8_t *packet) {
	ssize_t n = read(host->fd, packet, HOST_IF_MAX_PACKET);
	return n > 0 ? (int) n : 0;
}

int host_if_write(struct host_if *host, const uint8_t *packet, int len) {
	return write(host->fd, packet, (size_t) len) == len ? 0 : -1;
}
