from importlib.metadata import PackageNotFoundError as _PackageNotFoundError
from importlib.metadata import version as _distribution_version

from .engine import S3FSEngine, s3fs_capabilities, s3fs_engine
from .session import S3FSSession


class _Registration:
    def build(self, *, mapping, spec, dsn):
        return s3fs_engine(mapping=mapping, spec=spec, dsn=dsn)

    def capabilities(self, *, spec=None, mapping=None):
        return s3fs_capabilities()


def register() -> None:
    from tigrbl.engine.registry import register_engine

    register_engine("s3fs", _Registration())


try:
    __version__ = _distribution_version("tigrbl_engine_s3fs")
except _PackageNotFoundError:
    # Source-only checkouts do not have installed distribution metadata.
    import tomllib as _tomllib
    from pathlib import Path as _Path

    with (_Path(__file__).resolve().parents[2] / "pyproject.toml").open("rb") as _manifest:
        __version__ = _tomllib.load(_manifest)["project"]["version"]
__all__ = [
    "S3FSEngine",
    "S3FSSession",
    "s3fs_engine",
    "s3fs_capabilities",
    "register",
]
