"""PyInstaller entry point for MultiDropRadio.exe (see build.ps1)."""
import sys

from multidrop_radio.service import main

sys.exit(main())
