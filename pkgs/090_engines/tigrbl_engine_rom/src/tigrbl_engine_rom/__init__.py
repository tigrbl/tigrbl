"""Read-only memory engine for Tigrbl."""

from importlib.metadata import PackageNotFoundError as _PackageNotFoundError
from importlib.metadata import version as _distribution_version

from .engine import ROMEngine
from .plugin import build_rom, capabilities, register
from .session import READ_ONLY_ERROR, ROMResult, ROMSession

__all__ = [
    "READ_ONLY_ERROR",
    "ROMEngine",
    "ROMResult",
    "ROMSession",
    "build_rom",
    "capabilities",
    "register",
    "__version__",
]

try:
    __version__ = _distribution_version("tigrbl_engine_rom")
except _PackageNotFoundError:
    # Source-only checkouts do not have installed distribution metadata.
    import tomllib as _tomllib
    from pathlib import Path as _Path

    with (_Path(__file__).resolve().parents[2] / "pyproject.toml").open("rb") as _manifest:
        __version__ = _tomllib.load(_manifest)["project"]["version"]
