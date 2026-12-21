# SPDX-License-Identifier: GPL-3.0-or-later
"""The radio program as its client sees it, without a card (Linux).

    python3 test_serve.py <multidrop-radio>
"""

import os
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import unittest

PROGRAM = os.path.abspath(sys.argv.pop(1)) if len(sys.argv) > 1 else "multidrop-radio"
HELLO, RX, TX, TX_STATUS, SET_CHANNEL, CHANNEL, FILTER, HEARTBEAT, STATS_REQ, STATS, BYE = range(1, 12)
DONE, LOST, ABORTED, REFUSED = 1, 2, 3, 4
YES, NO, NOT_REQUESTED = 1, 2, 3
AWDL = bytes.fromhex("00250 0ff9473".replace(" ", ""))
A, B = bytes.fromhex("020000000001"), bytes.fromhex("020000000002")


def frame(to: bytes, sender: bytes, body=b"", data=False) -> bytes:
    return (b"\x08\x00" if data else b"\xd0\x00") + b"\0\0" + to + sender + AWDL + b"\0\0" + body


class Radio:
    def __init__(self, folder: str, name: str, *args: str):
        self.path = f"{folder}/{name}.sock"
        self.log = open(f"{folder}/{name}.log", "w+")
        self.process = subprocess.Popen(
            [PROGRAM, "serve", "--card", "loopback", "--channel", "44", "--name", self.path, *args],
            stdout=self.log, stderr=subprocess.STDOUT)
        self.socket = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
        self.socket.settimeout(3)
        for _ in range(100):
            try:
                self.socket.connect(self.path)
                break
            except (FileNotFoundError, ConnectionRefusedError):
                time.sleep(0.02)
        self.hello = self.wait(HELLO)

    def send(self, kind: int, payload=b""):
        self.socket.send(struct.pack("<HHI", kind, 0, len(payload)) + payload)

    def transmit(self, cookie: int, frame: bytes, rate=24):
        self.send(TX, struct.pack("<IBBHIB", cookie, 0, 0, 9, 1 << 2, rate) + frame)

    def next(self):
        data = self.socket.recv(8192)
        if not data:
            return None, b""
        kind, _, length = struct.unpack_from("<HHI", data)
        assert length == len(data) - 8
        return kind, data[8:]

    def wait(self, kind: int, seconds=3.0) -> bytes:
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            got, payload = self.next()
            if got == kind:
                return payload
            assert got is not None, "the radio hung up"
        raise AssertionError(f"no message {kind}")

    def status(self, seconds=3.0):
        cookie, result, acked, attempts, _, _, _ = struct.unpack("<IBBBBIi", self.wait(TX_STATUS, seconds))
        return cookie, result, acked, attempts

    def frame(self) -> bytes:
        payload = self.wait(RX)
        return payload[struct.unpack_from("<H", payload, 2)[0]:]

    def end(self) -> int:
        self.socket.close()
        self.log.close()
        return self.process.wait(10)


class Serve(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.radios = []

    def radio(self, name="a", *args) -> Radio:
        r = Radio(self.folder, name, *args)
        self.addCleanup(self.finish, r)
        return r

    def finish(self, r: Radio):
        code = r.end()
        with open(r.log.name) as f:
            log = f.read()
        self.assertIn(code, (0, 1), log)
        self.assertNotIn("Sanitizer", log)
        self.assertIn(" end\n", log)

    def pair(self):
        # Two free UDP ports.
        with socket.socket(type=socket.SOCK_DGRAM) as x, socket.socket(type=socket.SOCK_DGRAM) as y:
            x.bind(("127.0.0.1", 0))
            y.bind(("127.0.0.1", 0))
            p, q = x.getsockname()[1], y.getsockname()[1]
        return (self.radio("a", "--air", f"{p}:{q}", "--mac", "02:00:00:00:00:01"),
                self.radio("b", "--air", f"{q}:{p}", "--mac", "02:00:00:00:00:02"))

    def test_hello(self):
        r = self.radio("a", "--mac", "02:00:00:00:00:01")
        version, channel, band, width, may_send = struct.unpack_from("<IBBBB", r.hello)
        self.assertEqual((version, channel, band, width, may_send), (1, 44, 1, 20, 1))
        self.assertEqual(r.hello[8:14], A)
        self.assertEqual(r.end(), 0)
        self.assertFalse(os.path.exists(r.path))

    def test_random_address(self):
        a, b = self.radio("a").hello[8:14], self.radio("b").hello[8:14]
        self.assertNotEqual(a, b)
        self.assertEqual((a[0] & 3, b[0] & 3), (2, 2))

    def test_only_awdl(self):
        r = self.radio()
        for _ in range(3):
            self.assertEqual(r.frame()[16:22], AWDL)
        r.send(FILTER, bytes(6))
        self.assertIn(0x80, {r.frame()[0] for _ in range(4)})       # now the beacon too

    def test_nobody_acknowledges(self):
        r = self.radio("a", "--mac", "02:00:00:00:00:01")
        r.transmit(7, frame(B, A))
        self.assertEqual(r.status(), (7, DONE, NO, 15))
        r.transmit(8, frame(b"\xff" * 6, A))
        self.assertEqual(r.status(), (8, DONE, NOT_REQUESTED, 1))

    def test_refused(self):
        r = self.radio("a", "--mac", "02:00:00:00:00:01")
        r.transmit(1, frame(B, B))                                  # not our address
        self.assertEqual(r.status()[:2], (1, REFUSED))
        r.send(TX, struct.pack("<I", 2) + b"\0\0\x40\0")           # no whole header
        self.assertEqual(r.status()[1], REFUSED)
        r.transmit(3, frame(B, A, bytes(4040 - 24)))                # too long
        self.assertEqual(r.status()[:2], (3, REFUSED))
        r.send(SET_CHANNEL, bytes([52]))                            # radar channel: listen only
        self.assertEqual(r.wait(CHANNEL)[:3], bytes([52, 1, 0]))
        r.transmit(4, frame(B, A))
        self.assertEqual(r.status()[:2], (4, REFUSED))

    def test_channel(self):
        r = self.radio()
        r.send(SET_CHANNEL, bytes([6]))
        self.assertEqual(r.wait(CHANNEL)[:3], bytes([6, 1, 1]))
        r.send(SET_CHANNEL, bytes([20]))
        self.assertEqual(r.wait(CHANNEL)[:2], bytes([6, 0]))        # stays

    def test_two_radios(self):
        a, b = self.pair()
        a.transmit(1, frame(B, A, b"hello", data=True))
        self.assertEqual(b.frame(), frame(B, A, b"hello", data=True))
        self.assertEqual(a.status(), (1, DONE, YES, 1))
        b.transmit(2, frame(b"\xff" * 6, B, b"all"))
        self.assertEqual(a.frame()[24:], b"all")
        b.send(SET_CHANNEL, bytes([6]))
        b.wait(CHANNEL)
        a.transmit(3, frame(B, A))
        self.assertEqual(a.status(), (3, DONE, NO, 15))             # not on the same channel any more

    def test_burst_keeps_order(self):
        a, b = self.pair()
        for i in range(400):                                        # the radio takes 64 at a time
            a.transmit(i, frame(B, A, struct.pack("<I", i) + bytes(1200), data=True))
        self.assertEqual([struct.unpack_from("<I", b.frame(), 24)[0] for _ in range(400)], list(range(400)))
        self.assertEqual({a.status()[:3] for _ in range(400)}, {(i, DONE, YES) for i in range(400)})
        a.send(STATS_REQ)
        stats = struct.unpack("<16I", a.wait(STATS))
        self.assertEqual((stats[6], stats[7], stats[8], stats[10]), (400, 0, 400, 400))

    def test_nonsense_ends_the_session(self):
        for message in (b"x", struct.pack("<HHI", 99, 0, 0), struct.pack("<HHI", HEARTBEAT, 0, 5),
                        struct.pack("<HHI", HELLO, 0, 0), bytes(9000)):
            with self.subTest(message=message[:8]):
                r = self.radio(f"n{len(message)}{message[0]}")
                r.socket.send(message)
                self.assertEqual(r.wait(BYE), struct.pack("<I", 3))
                self.assertEqual(r.end(), 1)

    def test_silence_ends_the_session(self):
        r = self.radio()
        start = time.monotonic()
        self.assertEqual(r.process.wait(8), 0)
        self.assertGreater(time.monotonic() - start, 4)

    def test_time_limit_and_stop(self):
        r = self.radio("a", "--max-seconds", "1")
        self.assertEqual(r.wait(BYE), struct.pack("<I", 1))
        self.assertEqual(r.process.wait(3), 0)
        r = self.radio("b")
        r.process.send_signal(signal.SIGTERM)
        self.assertEqual(r.wait(BYE), struct.pack("<I", 1))
        self.assertEqual(r.process.wait(3), 0)

    def test_client_dies(self):
        r = self.radio()
        self.assertEqual(r.end(), 0)

    def test_second_radio(self):
        r = self.radio()
        second = subprocess.run([PROGRAM, "serve", "--card", "loopback", "--channel", "6", "--name", r.path],
                                capture_output=True, text=True, timeout=5)
        self.assertEqual(second.returncode, 1)
        self.assertIn("cannot open", second.stdout)
        r.send(HEARTBEAT)
        r.frame()                                                   # the first one does not care

    def test_arguments(self):
        for args in ([], ["serve"], ["serve", "--card", "loopback"], ["serve", "--card", "x", "--channel", "6"],
                     ["serve", "--card", "mt7925", "--channel", "44"],
                     ["serve", "--card", "loopback", "--channel", "6", "--country", "de"],
                     ["serve", "--card", "loopback", "--channel", "6", "--data-rate", "11"],
                     ["serve", "--card", "loopback", "--channel", "6", "--mac", "01:00:00:00:00:01"],
                     ["serve", "--card", "loopback", "--channel", "6", "--mac", "02:00:00:00:00:01x"],
                     ["serve", "--card", "loopback", "--channel", "178"]):
            with self.subTest(args=args):
                self.assertEqual(subprocess.run([PROGRAM, *args], capture_output=True, timeout=5).returncode, 2)

    def test_channel_without_permission(self):
        r = subprocess.run([PROGRAM, "serve", "--card", "loopback", "--channel", "52"], capture_output=True, timeout=5)
        self.assertEqual(r.returncode, 3)

    def test_memory(self):
        r = subprocess.run([PROGRAM, "memory"], capture_output=True, text=True, timeout=5)
        self.assertEqual(r.returncode, 0, r.stdout)
        self.assertIn("ok", r.stdout)


if __name__ == "__main__":
    unittest.main(verbosity=1)
