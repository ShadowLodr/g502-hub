"""What kind of build this is. The Windows .exe is a frozen PyInstaller build with no git
checkout beside it, so packaging/windows/build.ps1 writes the commit it was built from here."""

import sys

FROZEN = bool(getattr(sys, "frozen", False))  # running from the PyInstaller .exe
COMMIT = ""  # full hash of the commit the .exe was built from; empty in a source copy
