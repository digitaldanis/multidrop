"""What every AWDL radio can do."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field

from multidrop.config import AirDropConfig


@dataclass
class Probe:
    """What a radio says about itself. `say` is for the user: what stands in
    the way, or how to get the program."""
    installed: bool = False
    ready: bool = False
    say: str = ""
    card: str = ""
    url: str = ""                 # where to get the program, if it is missing
    keeps_wifi: bool | None = None      # normal Wi-Fi stays on; None = unknown
    wrong_channel: bool = False   # only the Wi-Fi's channel is in the way
    details: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


class Radio(ABC):
    """Brings `awdl0` up and down. start() may only be undone by stop(); a
    radio must end its session by itself if MultiDrop dies."""

    name = ""                     # shown to the user

    @abstractmethod
    async def probe(self) -> Probe:
        """Read-only and without admin rights; never raises for a missing program."""

    @abstractmethod
    async def start(self, seconds: int) -> None:
        """Bring the radio up; TransferError says why it did not work."""

    @abstractmethod
    async def stop(self) -> None:
        """Give the Wi-Fi card back, also after a start() that failed halfway.
        Does nothing if there is nothing of ours to undo."""

    def in_charge(self) -> bool:
        """Does `awdl0` belong to this radio, even while MultiDrop has not asked
        for it? Then only the AirDrop switch decides whether we use it."""
        return False

    async def alive(self) -> bool:
        """Still up? Called every few seconds while on, also to keep it up."""
        return True

    def announce(self, cfg: AirDropConfig) -> None:
        """Adjust how AirDrop announces itself on this radio."""


__all__ = ["Probe", "Radio"]
