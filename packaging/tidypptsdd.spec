# PyInstaller spec: build with `pyinstaller packaging/tidypptsdd.spec`
# (from the repository root, with the package installed: pip install .[exe]).
# Playwright's driver is bundled by the PyInstaller hook; no browser is bundled:
# the exe drives the Chrome or Edge installed on the computer.
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

here = Path(SPECPATH)

a = Analysis(
    [str(here / "tidypptsdd_app.py")],
    datas=collect_data_files("sv_ttk"),  # the theme's Tcl files and images
    hiddenimports=["tidypptsdd.gui", "tidypptsdd.schedule", "tidypptsdd.config", "sv_ttk"],
    excludes=["IPython", "jupyter", "notebook", "pytest", "numpy", "pandas", "matplotlib",
              "PyQt5", "PyQt6", "PySide2", "PySide6"],
    noarchive=False,
)
pyz = PYZ(a.pure)
exe = EXE(
    pyz, a.scripts, [],
    exclude_binaries=True,
    name="tidypptsdd",
    console=False,          # a window app; scheduled runs write a log file instead
    upx=False,
)
coll = COLLECT(exe, a.binaries, a.datas, name="tidypptsdd", upx=False)
