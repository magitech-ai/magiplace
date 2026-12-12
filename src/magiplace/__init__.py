"""Magitech Web and Desktop hosts over NiceGUI."""

from importlib.metadata import PackageNotFoundError, version

__all__ = ["__version__"]

try:
    __version__ = version("magiplace")
except PackageNotFoundError:  # pragma: no cover - editable fallback
    __version__ = "0.2.10"
