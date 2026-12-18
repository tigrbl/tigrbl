"""tigrbl_engine_inmemcache package."""

from importlib.metadata import version as _distribution_version

from .plugin import register

__all__ = ["register", "__version__"]
__version__ = _distribution_version("tigrbl_engine_inmemcache")
