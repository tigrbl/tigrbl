from importlib.metadata import PackageNotFoundError as _PackageNotFoundError
from importlib.metadata import version as _distribution_version

from .dedupe import DedupeSet
from .engine import DedupeEngine
from .plugin import build_memdedupe, register
from .session import AsyncDedupeSession, DedupeSession

__all__ = [
    "AsyncDedupeSession",
    "DedupeEngine",
    "DedupeSession",
    "DedupeSet",
    "__version__",
    "build_memdedupe",
    "register",
]
try:
    __version__ = _distribution_version("tigrbl_engine_memdedupe")
except _PackageNotFoundError:
    # Source-only checkouts do not have installed distribution metadata.
    import tomllib as _tomllib
    from pathlib import Path as _Path

    with (_Path(__file__).resolve().parents[2] / "pyproject.toml").open("rb") as _manifest:
        __version__ = _tomllib.load(_manifest)["project"]["version"]
