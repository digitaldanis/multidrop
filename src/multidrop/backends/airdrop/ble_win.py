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


class BleError(Exception):
    pass


class WinAdvertiser:
    def __init__(self, company: int, value: bytes):
        self.company = company
        self.value = value
        self._publisher = None

    async def start(self) -> str:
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
                return "windows"
            if state in (status.ABORTED, status.STOPPED):
                await self.stop()
                raise BleError("BLE advertising unavailable: Bluetooth is off or the "
                               "adapter cannot advertise")
            await asyncio.sleep(0.1)
        await self.stop()
        raise BleError("BLE advertising unavailable: Bluetooth did not start in time")

    async def stop(self) -> None:
        publisher, self._publisher = self._publisher, None
        if publisher is None:
            return
        try:
            publisher.stop()
        except Exception as e:
            log.debug("stopping the advertisement failed: %s", e)
