"""The desktop app's parts (GTK 4, libadwaita), started by multidrop/desktop.py.

Runs under the system Python, which has GTK but not the venv's packages: only
the standard library and gi here, nothing from the rest of multidrop.

  common.py    names and small helpers
  service.py   multidropd: its API and keeping it running
  screens.py   AirPlay screen mirroring (doubletake)
  speakers.py  AirPlay audio (PipeWire)
  toolkit.py   GTK helpers and widgets for old and new versions
  tray.py      top bar icon and menu
  window.py    the window
  app.py       the application that ties them together
"""
