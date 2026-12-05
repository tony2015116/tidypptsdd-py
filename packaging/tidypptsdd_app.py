"""Entry point of the exe: without arguments the window opens;
with arguments it is the command line (`tidypptsdd.exe run ...`)."""

import sys

from tidypptsdd._tkcheck import setup_tcl_tk
from tidypptsdd.cli import main

if __name__ == "__main__":
    setup_tcl_tk()
    sys.exit(main())
