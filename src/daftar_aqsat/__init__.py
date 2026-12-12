"""Daftar Al-Aqsat desktop application."""
from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version("daftar-al-aqsat")
except PackageNotFoundError:  # source tree without installation
    # Keep in sync with pyproject.toml (the single version source).
    __version__ = "0.2.0"
