"""Download CSV reports of pig performance test stations through Chrome or Edge."""

from ._version import __version__
from .downloader import Settings, run_download

__all__ = ["Settings", "run_download", "__version__"]
