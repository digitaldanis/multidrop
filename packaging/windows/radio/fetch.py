#!/usr/bin/env python3
"""Fetch what the AirDrop radio for Windows needs from others, by checksum.

    python packaging/windows/radio/fetch.py build/download [firmware]

    firmware/    MediaTek's firmware for its Wi-Fi chips, unmodified, with its
                 licence (it may be passed on with that text)
    wintun/      the network adapter driver of the WireGuard project, signed
    wdk/         headers, a library and tools of Microsoft's driver kit; only
                 used to build, not passed on
"""

from __future__ import annotations

import hashlib
import io
import sys
import time
import urllib.request
import zipfile
from pathlib import Path

MT7925 = "3c11e660d3a8f8b35e12809b4b721a722b597148"
MT7961 = "20231211"
MT7920 = "20260410"             # the first ones could not be tuned like the others'
LINUX_FIRMWARE = (
    "https://gitlab.com/kernel-firmware/linux-firmware/-/raw/{ref}/{path}",
    "https://git.kernel.org/pub/scm/linux/kernel/git/firmware/linux-firmware.git/plain/{path}?id={ref}",
)
FIRMWARE = [        # ref, path, SHA-256
    (MT7925, "mediatek/mt7925/WIFI_MT7925_PATCH_MCU_1_1_hdr.bin",
     "8eb46014d2a6b4124472eee7476d995008a6f40b1daffef87eb42f30d98699e1"),
    (MT7925, "mediatek/mt7925/WIFI_RAM_CODE_MT7925_1_1.bin",
     "23ff53b4bb639b30481e2e06bb1688569ad1ba971b897936db539882abfbd120"),
    (MT7925, "LICENSES/LICENCE.mediatek",
     "a90d3f66704d85889945fec5525ea77622549da83aced1aac99828383f8f1805"),
    (MT7961, "mediatek/WIFI_MT7961_patch_mcu_1_2_hdr.bin",
     "7085fc6ef8cd054e7ec29c9b4a4bf0ce34f43d479f8e7565c867cc5bb420ae5f"),
    (MT7961, "mediatek/WIFI_RAM_CODE_MT7961_1.bin",
     "91f2a24c3238668a6e6d5b6c7ce69c1c1ed0e20238ffe594be95279d0fe8792c"),
    (MT7961, "mediatek/WIFI_MT7922_patch_mcu_1_1_hdr.bin",
     "7715c4f39283bc85a3d058d9cc1c587a3a3e490bd354de46c7600da0227418c2"),
    (MT7961, "mediatek/WIFI_RAM_CODE_MT7922_1.bin",
     "7d23466438c540586f123b7f2a3d93a9dad2b2495ea60184b11c43f747b84088"),
    (MT7920, "mediatek/WIFI_MT7961_patch_mcu_1a_2_hdr.bin",
     "a766c4e39815e554c80ce5b1596095ff283a60db93356679fecd6494f71cee23"),
    (MT7920, "mediatek/WIFI_RAM_CODE_MT7961_1a.bin",
     "3edec74ffe341b917e7fa4ddb2b68851411f2416555f10619a5900fa4b141e6c"),
]
WINTUN = ("https://www.wintun.net/builds/wintun-0.14.1.zip",
          "07c256185d6ee3652e09fa55c0b673e2624b565e02c4b9091c79ca7d2f24ef51")
WDK = ("https://api.nuget.org/v3-flatcontainer/microsoft.windows.wdk.x64/10.0.28000.2526/"
       "microsoft.windows.wdk.x64.10.0.28000.2526.nupkg",
       "63c939fb5a79295bf40e941db592681272219b04edff095fe2f3d123e5579a90")
WDK_PARTS = ("/umdf/2.31/", "/umdf/x64/2.31/", "/bin/10.0.28000.0/x86/", "/x64/infverif")


def get(urls: list[str], checksum: str) -> bytes:
    problem = ""
    for attempt in range(4):
        for url in urls:
            try:
                request = urllib.request.Request(url, headers={"User-Agent": "curl/8"})
                with urllib.request.urlopen(request, timeout=60) as reply:
                    data = reply.read()
            except OSError as e:
                problem = f"{url}: {e}"
            else:
                found = hashlib.sha256(data).hexdigest()
                if found == checksum:
                    return data
                problem = f"{url}: checksum {found}, expected {checksum}"
            print(problem, file=sys.stderr)
        time.sleep(5 * attempt + 1)
    raise SystemExit(f"not fetched: {problem}")


def main(out: Path, only_firmware: bool = False) -> None:
    folder = out / "firmware"
    folder.mkdir(parents=True, exist_ok=True)
    for ref, path, checksum in FIRMWARE:
        data = get([u.format(ref=ref, path=path) for u in LINUX_FIRMWARE], checksum)
        (folder / Path(path).name).write_bytes(data)
        print("firmware", Path(path).name, len(data))
    if only_firmware:           # for the tests of the chip code
        return

    folder = out / "wintun"
    folder.mkdir(exist_ok=True)
    with zipfile.ZipFile(io.BytesIO(get([WINTUN[0]], WINTUN[1]))) as z:
        (folder / "wintun.dll").write_bytes(z.read("wintun/bin/amd64/wintun.dll"))
        (folder / "LICENSE.txt").write_bytes(z.read("wintun/LICENSE.txt"))
    print("wintun 0.14.1")

    with zipfile.ZipFile(io.BytesIO(get([WDK[0]], WDK[1]))) as z:
        parts = [n for n in z.namelist() if any(p in n for p in WDK_PARTS)]
        z.extractall(out / "wdk", parts)
    print("driver kit:", len(parts), "files")


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3) or sys.argv[2:] not in ([], ["firmware"]):
        raise SystemExit(__doc__)
    main(Path(sys.argv[1]), only_firmware=len(sys.argv) == 3)
