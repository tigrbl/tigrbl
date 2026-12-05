"""S3FS transport for conditional catalog operations."""

from botocore.session import get_session
from fsspec.asyn import sync
from tigrbl_engine_s3.migrations import (
    S3MigrationProvider,
    check_content_length,
    require_conditional_model,
)


def service_model():
    return get_session().get_service_model("s3")


def fs_provider(engine, key):
    fs = engine.fs
    require_conditional_model(service_model())
    if not callable(getattr(fs, "call_s3", None)) or getattr(fs, "asynchronous", False):
        raise ValueError("publication requires a synchronous S3FileSystem")

    # Check the actual client model. S3FS may silently discard unknown request
    # fields, which would otherwise turn the conditional write into a plain PUT.
    async def inspect_model():
        await fs.set_session()
        return (await fs.get_s3(engine.bucket)).meta.service_model

    require_conditional_model(sync(fs.loop, inspect_model))

    async def read(**kwargs):
        response = await fs._call_s3("get_object", **kwargs)
        try:
            check_content_length(response)
            data = await response["Body"].read()
        finally:
            response["Body"].close()
        return response, data

    path = engine.object_path(key).split("/", 1)[1]
    return S3MigrationProvider(
        engine.bucket,
        path,
        lambda **kwargs: sync(fs.loop, read, **kwargs),
        lambda **kwargs: fs.call_s3("put_object", **kwargs),
        lambda **kwargs: fs.call_s3("head_bucket", **kwargs),
    )
