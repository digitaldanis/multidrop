"""MultiDrop's AirDrop radio on Windows: the service that lends out the Wi-Fi card.

AirDrop needs AWDL, and Windows' own Wi-Fi drivers cannot do that. For a few
minutes this service puts a tiny driver of ours on the card and runs our radio
on it (native/), then gives the card back to its maker's driver. The user has
no Wi-Fi in between.

    session.py   what happens in which order, and that Wi-Fi always comes back
    system.py    how Windows does each step
    pipe.py      how MultiDrop talks to the service
    service.py   the Windows service itself, MultiDropRadio.exe

Runs as SYSTEM from Program Files, so it has no dependencies outside the
standard library and takes nothing from the user but a time and a country.

The way of lending and giving back follows mtdrop by jp10b (GPL-3.0-or-later,
https://github.com/jp10b/mtdrop, service/), which found out what works on real
computers; the code here is our own.
"""

SERVICE = "MultiDropRadio"
