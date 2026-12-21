/* SPDX-License-Identifier: GPL-3.0-or-later */
/* The libev subset from compat/ev.h on ppoll(). The timer half follows
 * io/win/ev.c (winawdl, GPL-3.0-or-later). */
#include <ev.h>

#include <poll.h>
#include <signal.h>
#include <stdint.h>
#include <time.h>

#define MAX_TIMERS 16
#define MAX_IOS 8
#define MAX_PENDING 32

struct ev_loop {
	ev_timer *timers[MAX_TIMERS];
	ev_io *ios[MAX_IOS];
	struct { ev_watcher *watcher; int revents; } pending[MAX_PENDING];
	int pending_count;
	volatile sig_atomic_t stop;
	int ready;
};

static struct ev_loop default_loop;

static uint64_t now_us(void) {
	struct timespec t;
	clock_gettime(CLOCK_MONOTONIC, &t);
	return (uint64_t) t.tv_sec * 1000000u + (uint64_t) t.tv_nsec / 1000u;
}

static uint64_t seconds_to_us(double seconds) {
	return seconds > 0 ? (uint64_t) (seconds * 1e6) : 0;
}

static void on_signal(int signal) {
	(void) signal;
	default_loop.stop = 1;
}

struct ev_loop *ev_default_loop(void) {
	if (!default_loop.ready) {
		/* No SA_RESTART: the signal ends the wait. */
		struct sigaction action = {.sa_handler = on_signal};
		sigaction(SIGINT, &action, NULL);
		sigaction(SIGTERM, &action, NULL);
		default_loop.ready = 1;
	}
	return &default_loop;
}

void ev_stop(struct ev_loop *loop) {
	loop->stop = 1;
}

void ev_feed_event(struct ev_loop *loop, void *watcher, int revents) {
	if (loop->pending_count == MAX_PENDING)
		return;
	loop->pending[loop->pending_count].watcher = watcher;
	loop->pending[loop->pending_count++].revents = revents;
}

void ev_timer_start(struct ev_loop *loop, ev_timer *timer) {
	timer->due_us = now_us() + seconds_to_us(timer->after);
	for (int i = 0; i < MAX_TIMERS && !timer->active; i++) {
		if (!loop->timers[i]) {
			loop->timers[i] = timer;
			timer->active = 1;
		}
	}
}

void ev_timer_stop(struct ev_loop *loop, ev_timer *timer) {
	for (int i = 0; i < MAX_TIMERS; i++)
		if (loop->timers[i] == timer)
			loop->timers[i] = NULL;
	timer->active = 0;
}

void ev_timer_again(struct ev_loop *loop, ev_timer *timer) {
	if (timer->repeat <= 0) {
		ev_timer_stop(loop, timer);
		return;
	}
	timer->after = timer->repeat;
	ev_timer_start(loop, timer);
}

void ev_io_start(struct ev_loop *loop, ev_io *io) {
	for (int i = 0; i < MAX_IOS && !io->active && io->fd > 0; i++) {
		if (!loop->ios[i]) {
			loop->ios[i] = io;
			io->active = 1;
		}
	}
}

void ev_signal_start(struct ev_loop *loop, ev_signal *signal) {
	(void) loop;
	signal->active = 1;
}

static void run_pending(struct ev_loop *loop) {
	/* Callbacks may feed new events; those wait for the next round. */
	struct ev_loop batch = *loop;
	loop->pending_count = 0;
	for (int i = 0; i < batch.pending_count; i++)
		batch.pending[i].watcher->cb(loop, batch.pending[i].watcher, batch.pending[i].revents);
}

static void run_due_timers(struct ev_loop *loop) {
	uint64_t now = now_us();
	for (int i = 0; i < MAX_TIMERS; i++) {
		ev_timer *timer = loop->timers[i];
		if (!timer || timer->due_us > now)
			continue;
		if (timer->repeat > 0) {
			/* Step from the deadline, so the period does not drift;
			 * start over after a long stall. */
			timer->due_us += seconds_to_us(timer->repeat);
			if (timer->due_us <= now)
				timer->due_us = now + seconds_to_us(timer->repeat);
		} else {
			ev_timer_stop(loop, timer);
		}
		timer->cb(loop, timer, EV_TIMER);
	}
}

static void wait_for_work(struct ev_loop *loop) {
	struct pollfd fds[MAX_IOS];
	ev_io *watchers[MAX_IOS];
	nfds_t count = 0;
	uint64_t now = now_us(), earliest = now + 1000000u; /* a stop signal waits no longer than this */
	for (int i = 0; i < MAX_TIMERS; i++)
		if (loop->timers[i] && loop->timers[i]->due_us < earliest)
			earliest = loop->timers[i]->due_us;
	for (int i = 0; i < MAX_IOS; i++) {
		if (!loop->ios[i])
			continue;
		watchers[count] = loop->ios[i];
		fds[count++] = (struct pollfd) {loop->ios[i]->fd, POLLIN, 0};
	}
	uint64_t wait = earliest > now ? earliest - now : 0;
	struct timespec timeout = {(time_t) (wait / 1000000u), (long) (wait % 1000000u) * 1000};
	if (ppoll(fds, count, &timeout, NULL) <= 0)
		return;
	for (nfds_t i = 0; i < count; i++)
		if (fds[i].revents)
			ev_feed_event(loop, watchers[i], EV_READ);
}

void ev_run(struct ev_loop *loop, int flags) {
	(void) flags;
	while (!loop->stop) {
		run_pending(loop);
		run_due_timers(loop);
		if (loop->pending_count == 0)
			wait_for_work(loop);
	}
}
