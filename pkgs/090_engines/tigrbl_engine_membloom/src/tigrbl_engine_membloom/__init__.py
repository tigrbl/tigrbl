"""tigrbl_engine_membloom package."""

from importlib.metadata import version as _distribution_version

__all__ = ["__version__", "register"]
__version__ = _distribution_version("tigrbl_engine_membloom")

from .plugin import register
