/* SPDX-License-Identifier: GPL-3.0-or-later */
/* multidrop-awdl: the AWDL daemon. OWL's protocol core
 * (jedbillyb/owl), driven by multidrop-radio.
 *
 * From raph559/winawdl, awdl/win/main.c @ 0db7031, as changed in mtdrop
 * (channel strategies, waiting for the radio, radio figures in the status
 * line); both GPL-3.0-or-later. Changed for MultiDrop: names of the pipe and
 * of the adapter. */
#include <getopt.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#ifdef _WIN32
#include <windows.h>
/* The radio client's reader thread logs too. */
static SRWLOCK redactor_lock = SRWLOCK_INIT;
#define LOCK_REDACTOR() AcquireSRWLockExclusive(&redactor_lock)
#define UNLOCK_REDACTOR() ReleaseSRWLockExclusive(&redactor_lock)
#else
#define LOCK_REDACTOR() (void) 0
#define UNLOCK_REDACTOR() (void) 0
#endif

#include "core.h"
#include "frame_fixup.h"
#include "host_if.h"
#include "internal.h"
#include "log.h"
#include "radio_client.h"
#include "redact.h"

#define STATUS_PERIOD_S 2.0
#define DEFAULT_CHANNEL 44
#define DEFAULT_STREAMS 2
/* Longer than most gaps between the frames of one aggregate, measured. */
#define DEFAULT_JOIN_WAIT_US 400

static const char usage[] =
	"usage: %s [options]\n"
	"  -c 6|44|149   the channel the radio was started on (default 44)\n"
	"  -S <name>     channel sequence: verbatim, rotate, pin, widen, intersect\n"
	"  -W <n>        how many empty slots 'widen' may fill\n"
	"  -w <s>        wait this long for the radio (default 60)\n"
	"  -p <pipe>     where the radio serves\n"
	"  -i <name>     name of the network adapter (default " HOST_IF_NAME ")\n"
	"  -n            no network adapter\n"
	"  -f            ignore weak peers (the radio's signal figures are not calibrated)\n"
	"  -s 1|2        spatial streams to announce (default 2)\n"
	"  -l            announce the long guard interval only\n"
	"  -j <us>       wait this long for a burst's next TCP segment, 0 = pass each on (default 400)\n"
	"  -r            no device addresses or names in the log\n"
	"  -v            log more, twice for everything\n";

static int shown_level = LOG_INFO;
static int redact_log;
static struct redactor redactor;

int __real_log_log(int level, const char *file, int line, const char *fmt, ...);

/* The linker sends every log_log call here, OWL's included (--wrap), so that
 * -r also covers the lines OWL formats itself. */
int __wrap_log_log(int level, const char *file, int line, const char *fmt, ...) {
	if (level > shown_level)
		return 0;
	va_list args, measured;
	va_start(args, fmt);
	va_copy(measured, args);
	int length = vsnprintf(NULL, 0, fmt, measured);
	va_end(measured);
	if (length < 0) {
		va_end(args);
		return 0;
	}
	char text[length + 1];
	vsnprintf(text, sizeof(text), fmt, args);
	va_end(args);
	if (!redact_log)
		return __real_log_log(level, file, line, "%s", text);

	/* Redacting never doubles a line's length. */
	char shown[2 * sizeof(text)];
	LOCK_REDACTOR();
	redact_line(&redactor, text, shown, sizeof(shown));
	UNLOCK_REDACTOR();
	return __real_log_log(level, file, line, "%s", shown);
}

static int channel_from_number(int number, struct awdl_chan *chan) {
	switch (number) {
		case 6:
			*chan = CHAN_OPCLASS_6;
			return 0;
		case 44:
			*chan = CHAN_OPCLASS_44;
			return 0;
		case 149:
			*chan = CHAN_OPCLASS_149;
			return 0;
		default:
			return -1;
	}
}

/* What each peer last said of its own place in the sync tree, which is all an
 * election goes by. Logged when the sync master changes: a master the device
 * being talked to does not share has cost a transfer 22 s. */
static void print_candidates(const struct daemon_state *state) {
	struct awdl_peer *peer;
	uint64_t now = clock_time_us();
	awdl_peers_it_t it = awdl_peers_it_new(state->awdl_state.peers.peers);
	while (awdl_peers_it_next(it, &peer) == PEERS_OK) {
		const struct awdl_election_state *said = &peer->election;
		char follows[18], master[18];
		snprintf(follows, sizeof(follows), "%s", ether_ntoa(&said->sync_addr));
		snprintf(master, sizeof(master), "%s", ether_ntoa(&said->master_addr));
		log_info("  %s%s follows %s under %s (met %u, ctr %u, height %u), itself (met %u, "
			 "ctr %u), heard %llu ms ago",
			 ether_ntoa(&peer->addr), peer->is_valid ? "" : " (not valid yet)", follows,
			 master, said->master_metric, said->master_counter, said->height,
			 said->self_metric, said->self_counter,
			 (unsigned long long) ((now - peer->last_update) / 1000));
	}
	awdl_peers_it_free(it);
}

static void print_status(struct ev_loop *loop, ev_timer *timer, int revents) {
	(void) loop;
	(void) revents;
	struct daemon_state *state = timer->data;
	const struct awdl_stats *stats = &state->awdl_state.stats;
	static struct ether_addr followed;
	if (memcmp(&followed, &state->awdl_state.election.sync_addr, sizeof(followed))) {
		followed = state->awdl_state.election.sync_addr;
		log_info("sync master is now %s, chosen among:", ether_ntoa(&followed));
		print_candidates(state);
	}
	char tree[256] = "";
	char joined[48] = "";
	awdl_election_tree_print(&state->awdl_state.election, tree, sizeof(tree));
	if (host_segments_joined())
		snprintf(joined, sizeof(joined), " (%llu joined)", host_segments_joined());
	struct radio_client_stats radio;
	unsigned long long delay_n;
	long long delay_mean, delay_min, delay_max;
	radio_client_get_stats(radio_connection(), &radio);
	rx_delay_take(&delay_n, &delay_mean, &delay_min, &delay_max);
	/* The sync tree stays last: redact.c hides everything up to the line's last bracket after an address
	 * unless that bracket holds the tree's "(met N, ctr N)". */
	log_info("radio: rx %llu (dropped %llu, delay us min %lld mean %lld max %lld over %llu), tx acked %llu, "
		 "not acked %llu, refused %llu, channel %u (switches %llu, failed %llu) | peers %d | rx action %llu, "
		 "data %llu%s | tx action %llu, data %llu (unicast %llu: deferred %llu for %llu ms, held %llu (run ending %llu), in radio write "
		 "%llu ms; host empty %llu) | sync tree %s",
		 radio.rx_frames, radio.rx_dropped, delay_min, delay_mean, delay_max, delay_n, radio.tx_acked,
		 radio.tx_not_acked, radio.tx_refused,
		 radio_client_channel(radio_connection()), radio.channel_switches, radio.channel_failures,
		 awdl_peers_length(state->awdl_state.peers.peers), stats->rx_action, stats->rx_data,
		 joined, stats->tx_action, stats->tx_data, (unsigned long long) stats->tx_data_unicast,
		 (unsigned long long) stats->tx_unicast_deferred, (unsigned long long) (stats->tx_unicast_deferred_us / 1000),
		 (unsigned long long) stats->tx_unicast_held, (unsigned long long) stats->tx_unicast_held_end,
		 (unsigned long long) (stats->tx_unicast_send_us / 1000), (unsigned long long) stats->host_empty, tree);
}

int main(int argc, char *argv[]) {
	int channel = DEFAULT_CHANNEL;
	int log_level = LOG_INFO;
	const char *host_name = HOST_IF_NAME;
	int streams = DEFAULT_STREAMS;
	int short_guard_interval = 1;
	int option;
	int filter_rssi = 0;
	enum awdl_chanseq_strategy strategy = AWDL_CHANSEQ_VERBATIM;
	int widen_max = 4;
	host_join_segments(DEFAULT_JOIN_WAIT_US);
	while ((option = getopt(argc, argv, "c:S:W:w:p:i:fnrs:lj:v")) != -1) {
		if (option == 'c') {
			channel = atoi(optarg);
		} else if (option == 'S') {
			if (!strcmp(optarg, "verbatim"))
				strategy = AWDL_CHANSEQ_VERBATIM;
			else if (!strcmp(optarg, "rotate"))
				strategy = AWDL_CHANSEQ_ROTATE;
			else if (!strcmp(optarg, "pin"))
				strategy = AWDL_CHANSEQ_PIN;
			else if (!strcmp(optarg, "widen"))
				strategy = AWDL_CHANSEQ_WIDEN;
			else if (!strcmp(optarg, "intersect"))
				strategy = AWDL_CHANSEQ_INTERSECT;
			else {
				fprintf(stderr, "unknown strategy '%s' (verbatim, rotate, pin, widen, intersect)\n",
					optarg);
				return EXIT_FAILURE;
			}
		} else if (option == 'W') {
			widen_max = atoi(optarg);
			if (widen_max < 0 || widen_max > AWDL_CHANSEQ_LENGTH) {
				fprintf(stderr, "-W must be 0..%d\n", AWDL_CHANSEQ_LENGTH);
				return EXIT_FAILURE;
			}
		} else if (option == 'w') {
			int seconds = atoi(optarg);
			if (seconds < 1 || seconds > 600) {
				fprintf(stderr, "-w must be 1..600\n");
				return EXIT_FAILURE;
			}
			radio_connect_timeout((unsigned) seconds * 1000u);
		} else if (option == 'f') {
			filter_rssi = 1;
		} else if (option == 'p') {
			radio_pipe_name(optarg);
		} else if (option == 'i') {
			host_name = optarg;
		} else if (option == 'n') {
			host_name = "";
		} else if (option == 'r') {
			redact_log = 1;
		} else if (option == 's') {
			streams = atoi(optarg);
		} else if (option == 'l') {
			short_guard_interval = 0;
		} else if (option == 'j') {
			host_join_segments(atoi(optarg));
		} else if (option == 'v') {
			if (log_level < LOG_TRACE)
				log_level++;
		} else {
			fprintf(stderr, usage, argv[0]);
			return EXIT_FAILURE;
		}
	}
	log_set_level(log_level);
	shown_level = log_level;

	struct awdl_chan chan;
	if (channel_from_number(channel, &chan) < 0) {
		log_error("unsupported channel %d (use 6, 44 or 149)", channel);
		return EXIT_FAILURE;
	}

	static struct daemon_state state;
	if (awdl_init(&state, "radio", host_name, chan, NULL) < 0) {
		log_error("could not start: is multidrop-radio running?");
		return EXIT_FAILURE;
	}
	if (radio_client_channel(radio_connection()) != channel) {
		log_error("the radio server is on channel %d, not %d",
			  radio_client_channel(radio_connection()), channel);
		awdl_free(&state);
		return EXIT_FAILURE;
	}
	frame_fixup_announce(streams == 2, short_guard_interval,
			     radio_client_width_mhz(radio_connection()));
	/* The radio's RSSI scale is not calibrated, so peers are not gated on it unless -f. */
	state.awdl_state.filter_rssi = filter_rssi;
	state.awdl_state.channel.strategy = strategy;
	state.awdl_state.channel.widen_max = widen_max;
	log_info("channel sequence strategy %s%s", strategy == AWDL_CHANSEQ_PIN ? "pin" :
		 strategy == AWDL_CHANSEQ_ROTATE ? "rotate" : strategy == AWDL_CHANSEQ_WIDEN ? "widen" :
		 strategy == AWDL_CHANSEQ_INTERSECT ? "intersect" : "verbatim",
		 strategy == AWDL_CHANSEQ_WIDEN ? " (see -W)" : "");
	log_info("AWDL address %s on channel %d", ether_ntoa(&state.io.if_ether_addr), channel);
	if (state.io.host_ifindex)
		log_info("host interface %s, index %d", state.io.host_ifname,
			 state.io.host_ifindex);

	struct ev_loop *loop = EV_DEFAULT;
	awdl_schedule(loop, &state);

	ev_timer status;
	status.data = &state;
	ev_timer_init(&status, print_status, STATUS_PERIOD_S, STATUS_PERIOD_S);
	ev_timer_start(loop, &status);

	ev_run(loop, 0);

	awdl_free(&state);
	return EXIT_SUCCESS;
}
