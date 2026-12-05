"""Tcl/Tk set-up and diagnosis for the desktop app (mainly the frozen exe)."""

from __future__ import annotations

import os
import sys
from pathlib import Path


def bundle_dir() -> Path | None:
    """Folder with the bundled files of the PyInstaller exe, else None."""
    meipass = getattr(sys, "_MEIPASS", None)
    return Path(meipass) if meipass else None


def setup_tcl_tk() -> None:
    """Point Tcl/Tk to the bundled script folders before tkinter starts.

    TCL_LIBRARY / TK_LIBRARY set by another program (R, Anaconda, QGIS ...)
    would make the bundled Tk load scripts of another version.
    """
    b = bundle_dir()
    if b is None:
        return
    if os.name == "nt":
        # Load the bundled Tcl/Tk DLLs by full path first. Otherwise Windows
        # may pick tcl86t.dll / tk86t.dll of another program on the PATH
        # (Anaconda, QGIS ...), whose version does not match the bundled
        # scripts ("Can't find a usable tk.tcl").
        import ctypes
        try:
            os.add_dll_directory(str(b))
        except (OSError, AttributeError):
            pass
        for name in ("tcl86t.dll", "tk86t.dll"):
            dll = b / name
            if dll.exists():
                try:
                    ctypes.WinDLL(str(dll))
                except OSError:
                    pass
    for var, sub in (("TCL_LIBRARY", "_tcl_data"), ("TK_LIBRARY", "_tk_data")):
        d = b / sub
        if d.is_dir():
            os.environ[var] = str(d)
        else:
            os.environ.pop(var, None)


