"""The Windows radio session on a pretended computer. The one thing that must
never happen: AirDrop is over and Wi-Fi is not back."""

import contextlib
import threading
import time
from dataclasses import replace

import pytest

from multidrop_radio.session import Card, Refused, Session, give_back, pick_channel

VENDOR = Card(r"PCI\VEN_14C3&DEV_7925&SUBSYS_1\4&1", "mt7925", "MediaTek Wi-Fi 7", "MediaTek, Inc.",
              "oem7.inf", "5.6.0.1", True)
OURS = replace(VENDOR, provider="MultiDrop", inf="oem42.inf", version="1.0")
GONE = replace(VENDOR, provider="", inf="", version="", started=False, problem=28)


class Child:
    def __init__(self, pc, name):
        self.pc, self.name, self.code, self.obeys = pc, name, None, True

    def exit_code(self):
        return self.code

    def kill(self):
        self.pc.did(f"kill {self.name}")
        self.code = -9

    def wait(self, seconds):
        if self.name == "radio" and self.obeys and self.pc.children["awdl"].code is not None:
            self.code = 0               # its client is gone
        return self.code is not None


class PC:
    """A computer with a clock of its own. `fail` names the calls that raise."""

    def __init__(self):
        self.current = VENDOR
        self.packages, self.fail, self.calls = [], set(), []
        self.taken = self.watchdog = False
        self.networks = ["home", "work"]        # of the adapter Windows shows now
        self.saved, self.online = None, True
        self.owed = False
        self.not_allowed = ()           # channels the radio refuses
        self.children, self.adapter, self.has_adapter = {}, True, True
        self.returns = True             # the maker's driver comes back by itself
        self.has_backup = True
        self.time, self.hook = 0.0, None

    def did(self, what):
        self.calls.append(what)
        if self.hook:
            self.hook(what)
        if what in self.fail:
            raise OSError(f"{what} failed")

    def log(self, text):
        self.calls.append(f"log: {text}")

    def now(self):
        return self.time

    def sleep(self, seconds):
        self.time += seconds

    def missing_files(self):
        return []

    def memory_problem(self):
        self.did("memory")
        return ""

    def card(self):
        return self.current

    def our_packages(self):
        return list(self.packages)

    def take_card(self, card):
        assert self.taken and self.watchdog and self.saved, "the card is touched too early"
        self.packages.append("oem42.inf")
        self.did("take, half")
        self.current, self.networks, self.online = OURS, [], False
        self.did("take")

    def remove_package(self, package):
        self.did("remove")
        self.packages.remove(package)
        self.current = VENDOR if self.returns else GONE

    def rescan(self):
        self.did("rescan")

    def backup_driver(self, card):
        self.did("backup")

    def restore_driver(self):
        self.did("restore driver")
        if self.has_backup:
            self.current = VENDOR
        return self.has_backup

    @contextlib.contextmanager
    def card_lock(self):
        yield

    def save_wifi(self, card):
        self.did("save")
        old = self.saved if self.owed else []
        self.saved = self.networks + [n for n in old if n not in self.networks]

    def restore_wifi(self, card):
        self.did("restore wifi")
        self.networks = list(self.saved)

    def owes_wifi(self):
        return self.owed

    def set_owes_wifi(self, owes):
        self.owed = owes

    def was_connected(self):
        return bool(self.saved)

    def connected(self, card):
        return self.online

    def reconnect(self, card):
        self.did("reconnect")
        self.online = bool(self.networks)

    def is_taken(self):
        return self.taken

    def set_taken(self, taken):
        self.taken = taken

    def arm_watchdog(self, seconds):
        self.did("arm")
        self.watchdog = True

    def disarm_watchdog(self):
        self.did("disarm")
        self.watchdog = False

    def stop_leftovers(self):
        self.did("leftovers")

    def start_radio(self, card, channel, country, seconds):
        self.did("radio")
        self.children["radio"] = Child(self, "radio")
        self.calls.append(f"channel {channel}")
        if channel in self.not_allowed:
            self.children["radio"].code = 3
            self.adapter = False
        else:
            self.adapter = self.has_adapter
        return self.children["radio"]

    def start_awdl(self, channel):
        self.did("awdl")
        self.children["awdl"] = Child(self, "awdl")
        return self.children["awdl"]

    def adapter_up(self):
        self.did("adapter")
        return self.adapter

    def assert_as_before(self):
        assert self.current == VENDOR and not self.packages
        assert self.networks == ["home", "work"] and self.online
        assert not self.taken and not self.watchdog and not self.owed
        assert all(c.code is not None for c in self.children.values())


@pytest.fixture
def pc(monkeypatch):
    monkeypatch.setattr("multidrop_radio.session.POLL", 0.01)
    monkeypatch.setattr("multidrop_radio.session.SHUTDOWN_GRACE", 0.01)
    return PC()


def wait_until(condition):
    end = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < end, "timeout"
        time.sleep(0.005)


def test_on_and_off(pc):
    session = Session(pc)
    session.start(600, "DE")
    assert session.status() == {"state": "on", "error": "", "channel": 44}
    assert pc.current == OURS and pc.taken and pc.watchdog
    session.stop()
    assert session.status() == {"state": "off", "error": "", "channel": 0}
    pc.assert_as_before()
    assert "kill radio" not in pc.calls         # it ended in order
    session.start(600, "DE")                    # and once more
    session.stop()
    pc.assert_as_before()


def test_ends_when_the_time_is_up(pc):
    session = Session(pc)
    session.start(600, "DE")
    pc.time += 601
    wait_until(lambda: session.state == "off")
    assert not session.error
    pc.assert_as_before()


@pytest.mark.parametrize("step", ["memory", "backup", "save", "arm", "take, half", "take", "radio",
                                  "awdl", "adapter"])
def test_wifi_is_back_when_a_step_of_the_start_fails(pc, step):
    pc.fail = {step}
    session = Session(pc)
    with pytest.raises(Refused, match=f"{step} failed"):
        session.start(600, "DE")
    assert session.state == "off"
    pc.assert_as_before()
    if step in ("memory", "backup", "save", "arm"):
        assert "take, half" not in pc.calls and "remove" not in pc.calls
    pc.fail = set()
    session.start(600, "DE")            # nothing is left in the way
    session.stop()


@pytest.mark.parametrize("name", ["radio", "awdl"])
def test_wifi_is_back_when_a_program_dies(pc, name):
    session = Session(pc)
    session.start(600, "DE")
    pc.children[name].code = 3
    wait_until(lambda: session.state == "off")
    assert "stopped by itself (3)" in session.error
    pc.assert_as_before()


def test_adapter_never_appears(pc):
    pc.has_adapter = False
    session = Session(pc)
    with pytest.raises(Refused, match="did not come up"):
        session.start(600, "DE")
    pc.assert_as_before()


def test_radio_that_does_not_listen_is_killed(pc):
    session = Session(pc)
    session.start(600, "DE")
    pc.children["radio"].obeys = False
    session.stop()
    assert pc.calls.index("kill awdl") < pc.calls.index("kill radio") < pc.calls.index("remove")
    pc.assert_as_before()


@pytest.mark.parametrize("step", ["memory", "save", "arm", "take", "radio", "adapter"])
def test_stop_during_the_start(pc, step):
    session = Session(pc)
    pc.hook = lambda what: session._stop.set() if what == step else None
    with pytest.raises(Refused, match="turned off again"):
        session.start(600, "DE")
    pc.assert_as_before()


def test_driver_that_does_not_return_comes_from_the_backup(pc):
    pc.returns = False
    session = Session(pc)
    session.start(600, "DE")
    session.stop()
    assert "restore driver" in pc.calls and not session.error
    pc.assert_as_before()


def test_card_that_stays_away_is_not_forgotten(pc):
    pc.returns = pc.has_backup = False
    session = Session(pc)
    session.start(600, "DE")
    session.stop()
    assert "could not be turned back on" in session.error
    assert pc.taken and pc.watchdog             # both try again later
    pc.has_backup = True
    assert give_back(pc)                        # the watchdog
    pc.assert_as_before()


@pytest.mark.parametrize("step", ["restore wifi", "reconnect", "disarm"])
def test_card_counts_as_back_even_if_a_comfort_fails(pc, step):
    session = Session(pc)
    session.start(600, "DE")
    pc.fail = {step}
    session.stop()
    assert pc.current == VENDOR and not pc.taken and not session.error
    assert pc.owed == (step == "restore wifi")


def test_connecting_is_tried_again(pc):
    """The network may be missing from the first scan of the new adapter."""
    session = Session(pc)
    session.start(600, "DE")
    connect, tries = pc.reconnect, []

    def reconnect(card):
        tries.append(pc.time)
        if len(tries) == 2:
            connect(card)
    pc.reconnect = reconnect
    session.stop()
    assert len(tries) == 2 and tries[1] - tries[0] >= 10
    pc.assert_as_before()


@pytest.mark.parametrize("again", ["session", "service"])
def test_networks_that_did_not_come_back_are_not_forgotten(pc, again):
    session = Session(pc)
    session.start(600, "DE")
    pc.fail = {"restore wifi"}
    session.stop()
    assert pc.networks == []                    # the new adapter knows none
    pc.fail = set()
    pc.networks = ["cafe"]                      # one the user added meanwhile
    if again == "service":
        Session(pc).recover()
        assert pc.networks == ["home", "work"] and not pc.owed
    else:
        session.start(600, "DE")
        session.stop()
        assert pc.networks == ["cafe", "home", "work"] and not pc.owed


def test_the_next_start_first_gives_a_card_back_that_stayed_away(pc):
    pc.returns = pc.has_backup = False
    session = Session(pc)
    session.start(600, "DE")
    session.stop()
    with pytest.raises(Refused, match="could not be turned back on"):
        session.start(600, "DE")
    assert pc.taken and pc.watchdog and pc.saved == ["home", "work"]
    pc.returns = pc.has_backup = True
    session.start(600, "DE")
    session.stop()
    pc.assert_as_before()


def test_another_channel_where_the_first_one_is_not_allowed(pc):
    pc.not_allowed = (44,)
    session = Session(pc)
    session.start(600, "DE")
    assert session.status() == {"state": "on", "error": "", "channel": 6}
    assert [c for c in pc.calls if c.startswith("channel")] == ["channel 44", "channel 6"]
    session.stop()
    pc.assert_as_before()
    pc.not_allowed = (44, 6)
    with pytest.raises(Refused, match="radio stopped by itself"):
        session.start(600, "DE")
    pc.assert_as_before()


def test_nothing_starts_once_the_service_ends(pc):
    session = Session(pc)
    session.start(600, "DE")
    session.close()
    pc.assert_as_before()
    with pytest.raises(Refused, match="about to end"):
        session.start(600, "DE")
    pc.assert_as_before()


def test_after_a_crash_the_next_start_gives_the_card_back(pc):
    Session(pc).start(600, "DE")                # and then the power goes
    for child in pc.children.values():
        child.code = 1
    session = Session(pc)
    session.recover()
    pc.assert_as_before()
    pc.calls.clear()
    session.recover()                           # nothing to do this time
    assert "remove" not in pc.calls


def test_shutdown_leaves_the_card_for_the_next_start(pc):
    session = Session(pc)
    session.start(600, "DE")
    session.leave_for_shutdown()
    session.stop()
    assert "remove" not in pc.calls and pc.taken and pc.watchdog
    Session(pc).recover()
    pc.assert_as_before()


@pytest.mark.parametrize("card,words", [
    (None, "no Wi-Fi card"),
    (replace(VENDOR, started=False, problem=22), "switched off"),
    (OURS, "switched off")])
def test_refuses_without_a_running_card(pc, card, words):
    pc.current = card
    with pytest.raises(Refused, match=words):
        Session(pc).start(600, "DE")
    assert not pc.taken and "arm" not in pc.calls


@pytest.mark.parametrize("seconds,country", [(5, "DE"), (99999, "DE"), ("600", "DE"), (True, "DE"),
                                             (600, "de"), (600, "D1"), (600, "DE --x"), (600, ""),
                                             (600, None)])
def test_takes_nothing_else_from_the_user(pc, seconds, country):
    with pytest.raises(Refused):
        Session(pc).start(seconds, str(country))
    assert not pc.calls


def test_one_at_a_time(pc):
    session = Session(pc)
    session.start(600, "DE")
    with pytest.raises(Refused, match="already on"):
        session.start(600, "DE")
    assert session.state == "on"
    threads = [threading.Thread(target=session.stop) for _ in range(3)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(5)
    pc.assert_as_before()


def test_channel():
    assert pick_channel("mt7925", "DE") == pick_channel("mt7921", "00") == 44
    assert pick_channel("mt7925", "US") == 149
    assert pick_channel("mt7921", "US") == 6
