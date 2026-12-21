"""The AirDrop wake-up advertisement on Windows (see ble.py).

Windows' own Bluetooth LE publisher sends it: no driver, no admin rights, and
it stops with the process. Windows puts the flags in front itself; the
manufacturer data (2 + 20 bytes) fits a legacy advertisement.
"""

from __future__ import annotations

import asyncio
import logging

log = logging.getLogger(__name__)

START_TIMEOUT = 5.0
# A running advertisement can end up "aborted" later: Bluetooth switched off,
# or on a combo Wi-Fi/Bluetooth chip a Wi-Fi reconfiguration (the AWDL radio
# program taking the card) resets Bluetooth. mtdrop then starts it again, a
# bounded number of times (app/Mtdrop.App/BleWake.cs: 10 times, 2 s apart).
WATCH_INTERVAL = 1.0
RESTART_DELAY = 2.0
MAX_RESTARTS = 10


class BleError(Exception):
    pass


class WinAdvertiser:
    def __init__(self, company: int, value: bytes):
        self.company = company
        self.value = value
        self._publisher = None
        self._watch: asyncio.Task | None = None
        self.restarts = 0

    async def start(self) -> str:
        await self._publish()
        self._watch = asyncio.ensure_future(self._keep())
        return "windows"

    async def _keep(self) -> None:
        from winrt.windows.devices.bluetooth.advertisement import (
            BluetoothLEAdvertisementPublisherStatus as status,
        )
        while self._publisher is not None:
            await asyncio.sleep(WATCH_INTERVAL)
            publisher = self._publisher
            if publisher is None or publisher.status != status.ABORTED:
                continue
            if self.restarts >= MAX_RESTARTS:
                log.warning("AirDrop wake-up: Bluetooth advertisement aborted, gave up after "
                            "%d restarts", self.restarts)
                return
            self.restarts += 1
            log.info("AirDrop wake-up: advertisement aborted, starting it again (%d)",
                     self.restarts)
            await asyncio.sleep(RESTART_DELAY)
            if self._publisher is not publisher:    # stopped meanwhile
                return
            try:
                await self._publish()
            except BleError as e:
                log.debug("restart failed: %s", e)
                self._publisher = publisher         # keep watching; try again

    async def _publish(self) -> None:
        try:
            from winrt.windows.devices.bluetooth.advertisement import (
                BluetoothLEAdvertisementPublisher,
                BluetoothLEAdvertisementPublisherStatus,
                BluetoothLEManufacturerData,
            )
        except ImportError as e:
            raise BleError(f"BLE advertising unavailable: {e}") from e
        status = BluetoothLEAdvertisementPublisherStatus
        try:
            publisher = BluetoothLEAdvertisementPublisher()
            publisher.advertisement.manufacturer_data.append(
                BluetoothLEManufacturerData(self.company, self.value))
            publisher.start()
        except Exception as e:      # WinRT raises OSError and its own types
            raise BleError(f"BLE advertising unavailable: {e}") from e
        self._publisher = publisher
        # Starting is asynchronous: without a radio (or with Bluetooth off)
        # the publisher ends up "aborted" a moment later.
        deadline = asyncio.get_running_loop().time() + START_TIMEOUT
        while asyncio.get_running_loop().time() < deadline:
            state = publisher.status
            if state == status.STARTED:
                return
            if state in (status.ABORTED, status.STOPPED):
                await self._stop_publisher()
                raise BleError("BLE advertising unavailable: Bluetooth is off or the "
                               "adapter cannot advertise")
            await asyncio.sleep(0.1)
        await self._stop_publisher()
        raise BleError("BLE advertising unavailable: Bluetooth did not start in time")

    async def stop(self) -> None:
        watch, self._watch = self._watch, None
        if watch is not None:
            watch.cancel()
        await self._stop_publisher()

    async def _stop_publisher(self) -> None:
        publisher, self._publisher = self._publisher, None
        if publisher is None:
            return
        try:
            publisher.stop()
        except Exception as e:
            log.debug("stopping the advertisement failed: %s", e)
