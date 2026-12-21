"""Names and small helpers."""

from __future__ import annotations

import os
from pathlib import Path

APP_ID = "org.multidrop.Multidrop"
APP_NAME = "MultiDrop"
PROTO = {"airdrop": "AirDrop", "quickshare": "Quick Share", "localsend": "LocalSend"}
AIRDROP_MINUTES = (10, 30, 60)
DEVICE_TTL = 90      # seconds a device stays listed after it was last found
# Pseudo device: Quick Share by QR code (the phone scans, then advertises
# itself with a token from the code; see backends/quickshare/qr.py).
QR_DEVICE = {"name": "Samsung/Android via QR code", "qr": True,
             "targets": [{"protocol": "quickshare"}]}


def runtime_dir() -> Path:
    # Same as multidrop.config.runtime_dir (not imported: the venv's
    # dependencies are not available under the system Python).
    base = os.environ.get("XDG_RUNTIME_DIR") or f"/tmp/multidrop-{os.getuid()}"
    return Path(base) / "multidrop"


def state_dir() -> Path:
    base = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local/state")
    return Path(base) / "multidrop"


def human_size(n: int | None) -> str:
    if n is None:
        return "?"
    size = float(n)
    for unit in ("B", "KB", "MB", "GB"):
        if size < 1000 or unit == "GB":
            return f"{size:.0f} {unit}" if unit == "B" else f"{size:.1f} {unit}".replace(".", ",")
        size /= 1000
    return ""
