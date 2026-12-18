from importlib.metadata import PackageNotFoundError as _PackageNotFoundError
from importlib.metadata import version as _distribution_version

from .engine import S3Engine, s3_capabilities, s3_engine
from .session import S3Session


class _Registration:
    def build(self, *, mapping, spec, dsn):
        return s3_engine(mapping=mapping, spec=spec, dsn=dsn)

    def operation_bindings(self, *, spec, table):
        from tigrbl_core._spec.engine_op_capabilities import EngineOpBinding, EngineOpCapability

        client = (spec.mapping or {}).get("client")
        def supports(*methods):
            return client is None or all(callable(getattr(client, m, None)) for m in methods)

        if supports("get_object"):
            yield EngineOpBinding(EngineOpCapability("blob.read", "1.0.0"), S3Session.read_blob)
            yield EngineOpBinding(EngineOpCapability("blob.read_stream", "1.0.0", ("bounded_memory",)), S3Session.open_reader)
        if supports("put_object"):
            yield EngineOpBinding(EngineOpCapability("blob.write", "1.0.0"), S3Session.put_object)
        if supports("put_object", "create_multipart_upload", "upload_part", "complete_multipart_upload", "abort_multipart_upload"):
            yield EngineOpBinding(EngineOpCapability("blob.write_stream", "1.0.0", ("bounded_memory", "abortable")), S3Session.open_writer)

    def capabilities(self, *, spec=None, mapping=None):
        return s3_capabilities()


def register() -> None:
    from tigrbl.engine.registry import register_engine

    register_engine("s3", _Registration())


try:
    __version__ = _distribution_version("tigrbl_engine_s3")
except _PackageNotFoundError:
    # Source-only checkouts do not have installed distribution metadata.
    import tomllib as _tomllib
    from pathlib import Path as _Path

    with (_Path(__file__).resolve().parents[2] / "pyproject.toml").open("rb") as _manifest:
        __version__ = _tomllib.load(_manifest)["project"]["version"]
__all__ = [
    "S3Engine",
    "S3Session",
    "s3_engine",
    "s3_capabilities",
    "register",
]
