"""CI: does MultiDrop.exe start while Windows blocks its ports (WinError 10013)?

Reserves 53317-53320 as Hyper-V, WSL and Docker do. Needs admin rights.
Usage: python test-blocked-ports.py MultiDrop.exe
"""

import ctypes
import socket
import subprocess
import sys

FIRST, COUNT = 53317, 4
api = ctypes.windll.iphlpapi
reserved = []
try:
    for kind in ("Tcp", "Udp"):
        r = getattr(api, f"CreatePersistent{kind}PortReservation")(
            socket.htons(FIRST), COUNT, ctypes.byref(ctypes.c_ulonglong()))
        if r:
            sys.exit(f"{kind} reservation failed: {r}")
        reserved.append(kind)
    try:
        with socket.socket() as s:
            s.bind(("0.0.0.0", FIRST))
        sys.exit("the port is not blocked, this test proves nothing")
    except OSError as e:
        print("blocked as wanted:", e)
    code = subprocess.run([sys.argv[1], "--selftest"], timeout=90).returncode
    print("MultiDrop.exe --selftest:", code)
finally:
    for kind in reserved:
        getattr(api, f"DeletePersistent{kind}PortReservation")(socket.htons(FIRST), COUNT)
sys.exit(code)
