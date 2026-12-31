"""What AirDrop's radio link asks of a TCP connection.

An iPhone listens on our channel only for some slots of every second, and
packets get lost in bunches. Each time nothing comes back, TCP waits twice as
long before it tries again, up to two minutes: a short gap in the radio turns
into a transfer that hangs.
"""

from __future__ import annotations

import asyncio
import contextlib
import socket
import struct
import sys

LINUX = sys.platform == "linux"
TCP_THIN_LINEAR_TIMEOUTS = 16
TCP_RTO_MAX_MS = 44             # since Linux 6.15; not in Python's socket module yet
RETRY_MS = 1000                 # the least the kernel takes
# Linux gives up after 15 tries, which would now be 15 seconds without radio.
GIVE_UP_MS = 120_000
TCP_INFO = struct.Struct("=100xI16xQ")      # tcpi_total_retrans, tcpi_bytes_acked


def keep_trying(transport: asyncio.BaseTransport | None) -> None:
    """Try again every second instead of ever more rarely (Linux 6.15). Older
    kernels only do so while next to nothing is under way."""
    sock = transport.get_extra_info("socket") if LINUX and transport else None
    if sock is None or sock.family not in (socket.AF_INET, socket.AF_INET6):
        return
    with contextlib.suppress(OSError):              # an older kernel lacks the last one
        for option, value in ((socket.TCP_USER_TIMEOUT, GIVE_UP_MS),
                              (TCP_THIN_LINEAR_TIMEOUTS, 1), (TCP_RTO_MAX_MS, RETRY_MS)):
            sock.setsockopt(socket.IPPROTO_TCP, option, value)


def confirmed(transport: asyncio.BaseTransport | None) -> tuple[int, int] | None:
    """Bytes the other side has confirmed on this connection, and packets that
    had to be sent again. None when it is closed, and where the system does not
    say (not Linux)."""
    sock = transport.get_extra_info("socket") if LINUX and transport else None
    if sock is None:
        return None
    try:
        again, acked = TCP_INFO.unpack(
            sock.getsockopt(socket.IPPROTO_TCP, socket.TCP_INFO, TCP_INFO.size))
    except (OSError, struct.error):     # closed, or a very old kernel
        return None
    return acked, again


__all__ = ["confirmed", "keep_trying"]
