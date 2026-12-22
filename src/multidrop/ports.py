"""Listening when the usual port cannot be had.

Windows keeps blocks of ports for Hyper-V, WSL and Docker. They are picked at
every start from 49152-65535 and can cover all of ours at once; binding one
then fails with WinError 10013 although no program uses it. Every port has a
fixed spare outside that range, so that the firewall rule can name it.
"""

from __future__ import annotations

import errno
import logging
from collections.abc import Awaitable, Callable
from typing import TypeVar

T = TypeVar("T")
log = logging.getLogger(__name__)


def in_use(e: OSError) -> bool:
    return e.errno in (errno.EADDRINUSE, 10048)         # Winsock's number


def forbidden(e: OSError) -> bool:
    return e.errno in (errno.EACCES, 10013)


def spare(port: int) -> int:
    """The port to use instead of `port`: 53317 -> 43317."""
    return port - 10000 if port > 20000 else port + 10000


async def listen(bind: Callable[[int], Awaitable[T]], port: int, what: str, *,
                 share: bool = True) -> T:
    """`bind(port)`, else with the spare port, else with any free one (0).
    With `share` false a port another program uses is an error."""
    for choice in ([port, spare(port), 0] if port else [0]):
        try:
            return await bind(choice)
        except OSError as e:
            if not choice or not (forbidden(e) or (share and in_use(e))):
                raise
            log.warning("%s port %d is %s, using another one", what, choice,
                        "in use" if in_use(e) else "blocked by the system")
    raise AssertionError("unreachable")
