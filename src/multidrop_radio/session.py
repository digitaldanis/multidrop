"""One loan of the Wi-Fi card: take it, run the radio, give it back.

The promise is that Wi-Fi comes back, whatever happens in between:

* nothing on the computer changes before everything that can be checked is,
* "the card is taken" is on disk before the card is touched, so the service
  finds it after a crash or a power cut and gives the card back,
* a scheduled task does the same if the service never runs again,
* every way out of a session leads through give_back().
"""

from __future__ import annotations

import threading
from collections.abc import Callable
from contextlib import AbstractContextManager
from dataclasses import dataclass
from typing import Protocol

SECONDS = (30, 3900)
ADAPTER_TIMEOUT = 45.0          # memory, radio firmware, AWDL daemon, network adapter
WATCHDOG_GRACE = 300            # for the start and for giving the card back
RADIO_MARGIN = 60               # the radio stops by itself, should we fail to stop it
POLL = 0.5
SHUTDOWN_GRACE = 3.0
VENDOR_TIMEOUT = 40.0
RECONNECT_TIMEOUT = 25.0
RECONNECT_AGAIN = 10.0          # longer than joining takes, or we would interrupt it
RETRY = 300                     # when the card did not come back
NOT_ALLOWED = 3                 # the radio's exit code: no sending on this channel here

# Where Apple devices meet on channel 149 instead of 44.
CHANNEL_149 = frozenset("AR AU BO BR CA CL CN CO CR EC GT HK HN IN KR MO MX MY NI NZ PA PE PH "
                        "PK PR PY SG SV TH TT TW US UY VE VN ZA".split())


class Refused(Exception):
    """Did not work, with a sentence for the user."""


@dataclass(frozen=True)
class Card:
    id: str                     # device instance
    chip: str                   # one of cards.CHIPS
    name: str = ""
    provider: str = ""          # of the driver that is on it now
    inf: str = ""
    version: str = ""
    started: bool = False
    problem: int = 0

    @property
    def on_vendor_driver(self) -> bool:
        return self.started and self.provider.lower().startswith("mediatek")

    def __str__(self) -> str:
        state = "running" if self.started else f"not running, problem {self.problem}"
        return f"{self.chip} with {self.provider or 'no driver'} {self.inf} {self.version} ({state})"


class Child(Protocol):
    def exit_code(self) -> int | None: ...
    def kill(self) -> None: ...
    def wait(self, seconds: float) -> bool: ...


class System(Protocol):
    """What a session needs of Windows (system.py; a pretended one in the tests)."""

    def log(self, text: str) -> None: ...
    def now(self) -> float: ...
    def sleep(self, seconds: float) -> None: ...
    def missing_files(self) -> list[str]: ...
    def memory_problem(self) -> str: ...

    def card(self) -> Card | None: ...
    def our_packages(self) -> list[str]: ...
    def take_card(self, card: Card) -> None: ...
    def remove_package(self, package: str) -> None: ...
    def rescan(self) -> None: ...
    def backup_driver(self, card: Card) -> None: ...
    def restore_driver(self) -> bool: ...
    def card_lock(self) -> AbstractContextManager: ...

    def save_wifi(self, card: Card) -> None: ...
    def restore_wifi(self, card: Card) -> None: ...
    def owes_wifi(self) -> bool: ...
    def set_owes_wifi(self, owes: bool) -> None: ...
    def was_connected(self) -> bool: ...
    def connected(self, card: Card) -> bool: ...
    def reconnect(self, card: Card) -> None: ...

    def is_taken(self) -> bool: ...
    def set_taken(self, taken: bool) -> None: ...
    def arm_watchdog(self, seconds: float) -> None: ...
    def disarm_watchdog(self) -> None: ...

    def stop_leftovers(self) -> None: ...
    def start_radio(self, card: Card, channel: int, country: str, seconds: int) -> Child: ...
    def start_awdl(self, channel: int) -> Child: ...
    def adapter_up(self) -> bool: ...


def pick_channel(chip: str, country: str) -> int:
    if country not in CHANNEL_149:
        return 44
    return 149 if chip == "mt7925" else 6       # the MT7921 family stays below channel 48


def give_back(system: System) -> bool:
    """Put the maker's driver back on the card and Wi-Fi back in order. Can be
    run at any time and any number of times. False if the card did not return."""
    with system.card_lock():
        # Removing our package makes Windows reset the card and look for the
        # best driver again. Putting the maker's driver over ours on the
        # running card instead has hung Windows (mtdrop, F-032).
        for package in system.our_packages():
            system.log(f"removing our driver {package}")
            system.remove_package(package)
        card = system.card()
        if not (card and card.on_vendor_driver):
            system.rescan()
            card = _wait_for_vendor(system)
        if not (card and card.on_vendor_driver):
            system.log(f"the maker's driver did not return by itself ({card}); installing its backup")
            if system.restore_driver():
                system.rescan()
                card = _wait_for_vendor(system)
        if not (card and card.on_vendor_driver):
            system.log(f"FAILED to give the card back: {card}")
            return False
        system.log(f"the card is back: {card}")
        # The adapter is a new one to Windows and knows no networks.
        _return_networks(system, card)
        if system.was_connected():
            _try(system, "reconnecting", lambda: _reconnect(system, card))
        system.set_taken(False)
        _try(system, "watchdog", system.disarm_watchdog)
        return True


def _return_networks(system: System, card: Card) -> None:
    """Until this worked completely the networks stay noted down."""
    if _try(system, "saved networks", lambda: system.restore_wifi(card)):
        _try(system, "saved networks", lambda: system.set_owes_wifi(False))


def _wait_for_vendor(system: System) -> Card | None:
    end = system.now() + VENDOR_TIMEOUT
    while True:
        card = system.card()
        if (card and card.on_vendor_driver) or system.now() >= end:
            return card
        system.sleep(0.7)


def _reconnect(system: System, card: Card) -> None:
    end = system.now() + RECONNECT_TIMEOUT
    system.sleep(1)
    ask = system.now()
    while not system.connected(card) and system.now() < end:
        if system.now() >= ask:         # the first time its scan may not have the network yet
            system.reconnect(card)
            ask = system.now() + RECONNECT_AGAIN
        system.sleep(POLL)
    system.log("Wi-Fi is connected" if system.connected(card) else "Wi-Fi is on but not connected yet")


def _try(system: System, what: str, step: Callable[[], object]) -> bool:
    try:
        step()
    except Exception as e:      # the card is back; the rest must not undo that
        system.log(f"{what}: {e}")
        return False
    return True


class Session:
    """start() and stop() come from the pipe, the session has its own thread."""

    def __init__(self, system: System):
        self.system = system
        self.state = "off"              # off, starting, on, stopping
        self.error = ""
        self.channel = 0
        self._lock = threading.Lock()
        self._settled = threading.Event()       # on, or off again
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._leave_card = False
        self._closed = False

    def recover(self) -> None:
        """At the start of the service: is there anything left to undo?"""
        self.system.stop_leftovers()
        if self.system.is_taken() or self.system.our_packages():
            self.system.log("the card was not given back last time")
            if not self._give_back():
                self.error = "Wi-Fi could not be turned back on. Restart the computer."
        elif self.system.owes_wifi() and (card := self.system.card()) and card.on_vendor_driver:
            _return_networks(self.system, card)

    def _give_back(self) -> bool:
        """give_back(), and a task that tries again if it did not work."""
        system = self.system
        try:
            if give_back(system):
                return True
        except Exception as e:
            system.log(f"giving the card back: {type(e).__name__}: {e}")
        _try(system, "watchdog", lambda: system.arm_watchdog(RETRY))
        return False

    def start(self, seconds: int, country: str) -> None:
        """Returns when AirDrop is on. Refused says why not; Wi-Fi is back then."""
        if type(seconds) is not int or not SECONDS[0] <= seconds <= SECONDS[1]:
            raise Refused(f"seconds: {SECONDS[0]} to {SECONDS[1]}")
        if country != "00" and not (len(country) == 2 and country.isascii() and country.isalpha()
                                    and country.isupper()):
            raise Refused("country: two capital letters")
        with self._lock:
            if self._closed:
                raise Refused("MultiDrop's radio is about to end. Try again in a moment.")
            if self.state != "off":
                raise Refused("AirDrop is already on or about to change")
            self.state, self.error = "starting", ""
            self._settled.clear()
            self._stop.clear()
            self._thread = threading.Thread(target=self._run, args=(seconds, country),
                                            name="session")
            self._thread.start()
        self._settled.wait()
        if self.state != "on":
            raise Refused(self.error or "AirDrop was turned off again")

    def stop(self) -> None:
        """Returns when Wi-Fi is back."""
        self._stop.set()
        thread = self._thread
        if thread is not None:
            thread.join()

    def close(self) -> None:
        """The service ends: stop(), and nothing starts any more."""
        with self._lock:
            self._closed = True
        self.stop()

    def leave_for_shutdown(self) -> None:
        """Windows is shutting down and gives us seconds, too few to give the
        card back in order: only stop the radio. recover() does it after the
        next start, or the watchdog."""
        self._leave_card = True
        self._stop.set()

    def status(self) -> dict:
        return {"state": self.state, "error": self.error, "channel": self.channel}

    # -- the session --------------------------------------------------------

    def _run(self, seconds: int, country: str) -> None:
        system = self.system
        children: list[Child] = []
        taken = False
        try:
            card = self._prepare()
            self._check_stop()
            system.arm_watchdog(seconds + WATCHDOG_GRACE)
            with system.card_lock():
                system.set_taken(True)
                taken = True
                system.set_owes_wifi(True)
                system.take_card(card)
            self._check_stop()
            self._radio(card, seconds, country, children)
            end = system.now() + seconds
            self.state = "on"
            self._settled.set()
            while system.now() < end and not self._stop.is_set():
                self._check_children(children)
                self._stop.wait(POLL)
            system.log("asked to stop" if self._stop.is_set() else "time is up")
        except Refused as e:
            self._failed(str(e))
        except Exception as e:
            self._failed(f"AirDrop stopped: {type(e).__name__}: {e}")
        finally:
            self.state = "stopping"
            self._end(children, taken)
            self.channel = 0
            with self._lock:            # start() must not come in between
                self.state = "off"
                self._settled.set()

    def _failed(self, why: str) -> None:
        if why:
            self.error = why
            self.system.log(f"session: {why}")

    def _check_stop(self) -> None:
        if self._stop.is_set():
            raise Refused("")

    def _prepare(self) -> Card:
        """Everything that can go wrong without having touched anything."""
        system = self.system
        if missing := system.missing_files():
            raise Refused(f"MultiDrop's radio is incomplete ({', '.join(missing)} missing). "
                          "Install MultiDrop again.")
        if (system.is_taken() or system.our_packages()) and not self._give_back():
            raise Refused("Wi-Fi could not be turned back on after the last time. Restart the "
                          "computer.")
        card = system.card()
        if card is None:
            raise Refused("There is no Wi-Fi card here that MultiDrop can use for AirDrop.")
        if not card.on_vendor_driver:
            raise Refused("The Wi-Fi card is switched off or not running. Turn Wi-Fi on in "
                          "Windows and try again.")
        system.log(f"session with {card}")
        if problem := system.memory_problem():
            raise Refused(f"Windows has no suitable memory left for the radio ({problem}). "
                          "Restart the computer and try again.")
        system.backup_driver(card)
        system.save_wifi(card)
        return card

    def _radio(self, card: Card, seconds: int, country: str, children: list[Child]) -> None:
        system = self.system
        self.channel = pick_channel(card.chip, country)
        while True:
            children.append(system.start_radio(card, self.channel, country, seconds + RADIO_MARGIN))
            children.append(system.start_awdl(self.channel))
            try:
                self._wait_for_adapter(children)
            except Refused:
                if children[0].exit_code() != NOT_ALLOWED or self.channel == 6:
                    raise
                system.log(f"the card may not send on channel {self.channel} here; trying 6")
                self._check_stop()
                _end_child(children[1], 0)
                children.clear()
                self.channel = 6        # allowed everywhere, and Apple devices visit it too
            else:
                system.log(f"AirDrop is on, channel {self.channel}")
                return

    def _wait_for_adapter(self, children: list[Child]) -> None:
        system = self.system
        end = system.now() + ADAPTER_TIMEOUT
        while not system.adapter_up():
            self._check_stop()
            self._check_children(children)
            if system.now() > end:
                raise Refused("The radio started, but the AirDrop network did not come up.")
            system.sleep(POLL)

    def _check_children(self, children: list[Child]) -> None:
        for name, child in zip(("radio", "AWDL program"), children, strict=False):
            if (code := child.exit_code()) is not None:
                # When Windows shuts down it ends the children first: wait to hear of it.
                self._stop.wait(SHUTDOWN_GRACE)
                raise Refused(f"The {name} stopped by itself ({code}).")

    def _end(self, children: list[Child], taken: bool) -> None:
        system = self.system
        # The AWDL program first: the radio then sees its client leave and
        # switches the card off in order. Our driver does it if that fails.
        had_client = len(children) == 2
        for child in reversed(children):
            patience = 15 if had_client and child is children[0] else 0
            _try(system, "stopping the radio", lambda c=child, p=patience: _end_child(c, p))
        if not taken:
            if not system.is_taken():
                _try(system, "watchdog", system.disarm_watchdog)
            return
        if self._leave_card:
            system.log("Windows is shutting down; Wi-Fi comes back after the next start")
            return
        if not self._give_back():
            self.error = ("Wi-Fi could not be turned back on. MultiDrop tries again in a few "
                          "minutes; restarting the computer helps too.")


def _end_child(child: Child, patience: float) -> None:
    if child.exit_code() is None and not (patience and child.wait(patience)):
        child.kill()
        child.wait(5)


__all__ = ["Card", "Child", "Refused", "Session", "System", "give_back", "pick_channel"]
