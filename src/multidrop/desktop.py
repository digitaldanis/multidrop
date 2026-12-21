"""MultiDrop: multidrop as a desktop app, like AirDrop on a Mac.

An icon in the top bar (StatusNotifierItem, shown by Ubuntu's AppIndicator
extension) with a menu: nearby devices, AirDrop on/off, received files. The
window shows nearby devices as bubbles; drop files on one, or click it, to
send. Files can also be dropped on the dock icon or sent from Nautilus
(Scripts > "Send with MultiDrop").

    /usr/bin/python3 src/multidrop/desktop.py --venv ~/multidrop/.venv [FILES...]

Installed by tools/install-desktop.sh. The app itself is in gtkapp/.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="multidrop-desktop", description=__doc__.splitlines()[0])
    p.add_argument("--venv", default=str(Path(__file__).resolve().parents[2] / ".venv"),
                   help="venv with multidrop installed (default: the checkout's .venv)")
    p.add_argument("--background", action="store_true",
                   help="only the top bar icon, no window (autostart)")
    p.add_argument("files", nargs="*", help="files to send (opens the device choice)")
    args = p.parse_args(argv)
    # Started as a file by the system Python: make the package importable.
    package = str(Path(__file__).resolve().parents[1])
    if package not in sys.path:
        sys.path.insert(0, package)
    from multidrop.gtkapp.app import run
    return run(Path(args.venv).expanduser(), args.background, args.files)


if __name__ == "__main__":
    sys.exit(main())
