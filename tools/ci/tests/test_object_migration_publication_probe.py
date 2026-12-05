"""Verify single-object publication on an opt-in disposable S3-compatible service."""

import os
from contextlib import contextmanager
from uuid import uuid4

import boto3
from botocore.exceptions import ClientError
import pytest
import s3fs

from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_s3 import register as register_s3
from tigrbl_engine_s3fs import register as register_s3fs
from tigrbl_migrations import SQLiteMigrationProvider
from tigrbl_migrations.errors import LockError
from tigrbl_migrations.testing import assert_transactional_migration_lifecycle


_KEY = "catalog"
_LOCK = "lease"


@pytest.fixture(params=("s3", "s3fs"))
def store(request):
    endpoint = os.getenv("TIGRBL_TEST_S3_ENDPOINT")
    if not endpoint:
        pytest.skip(
            "set TIGRBL_TEST_S3_ENDPOINT for disposable S3-compatible integration"
        )
    access = os.environ["TIGRBL_TEST_S3_ACCESS_KEY"]
    secret = os.environ["TIGRBL_TEST_S3_SECRET_KEY"]
    client = boto3.client(
        "s3",
        endpoint_url=endpoint,
        aws_access_key_id=access,
        aws_secret_access_key=secret,
        region_name="us-east-1",
    )
    bucket = f"tigrbl-migration-{uuid4().hex}"
    client.create_bucket(Bucket=bucket)
    try:
        if request.param == "s3":
            register_s3()
            config = {"client": client}
            put = client.put_object
        else:
            register_s3fs()
            fs = s3fs.S3FileSystem(
                key=access,
                secret=secret,
                endpoint_url=endpoint,
                client_kwargs={"region_name": "us-east-1"},
                skip_instance_cache=True,
            )
            config = {"fs": fs}
            put = lambda **kwargs: fs.call_s3("put_object", **kwargs)
        spec = EngineSpec.from_any({"kind": request.param, "bucket": bucket, **config})
        yield spec, client, bucket, put
    finally:
        for item in client.list_objects_v2(Bucket=bucket).get("Contents", ()):
            client.delete_object(Bucket=bucket, Key=item["Key"])
        client.delete_bucket(Bucket=bucket)
        client.close()


class ConditionalCatalogProbe:
    """Test-only writer. Production lease recovery is intentionally absent."""

    def __init__(self, store, tmp_path):
        self.spec, self.client, self.bucket, self.put = store
        self.root = tmp_path

    def image(self):
        try:
            response = self.client.get_object(Bucket=self.bucket, Key=_KEY)
        except ClientError as error:
            if error.response["ResponseMetadata"]["HTTPStatusCode"] == 404:
                return None, None
            raise
        with response["Body"] as stream:
            return response["ETag"], stream.read()

    def publish(self, etag, body):
        condition = {"IfNoneMatch": "*"} if etag is None else {"IfMatch": etag}
        self.put(Bucket=self.bucket, Key=_KEY, Body=body, **condition)

    @contextmanager
    def transaction(self):
        # The probe can release after a handled failure. A process death can
        # leave this marker behind, so it cannot qualify as an engine provider.
        try:
            self.put(Bucket=self.bucket, Key=_LOCK, Body=b"active", IfNoneMatch="*")
        except (ClientError, OSError) as error:
            if _precondition_failed(error):
                raise LockError("publication already locked") from error
            raise
        try:
            tag, image = self.image()
            path = self.root / f"{uuid4().hex}.db"
            if image is not None:
                path.write_bytes(image)
            with SQLiteMigrationProvider(path).transaction() as connection:
                yield connection
            self.publish(tag, path.read_bytes())
        finally:
            self.client.delete_object(Bucket=self.bucket, Key=_LOCK)

    @contextmanager
    def inspect(self):
        _, image = self.image()
        path = self.root / f"{uuid4().hex}.db"
        if image is not None:
            path.write_bytes(image)
        with SQLiteMigrationProvider(path).inspect() as inspected:
            yield inspected


def test_conditional_generation_visible_through_registered_readers(store, tmp_path):
    spec, _, _, _ = store
    probe = ConditionalCatalogProbe(store, tmp_path)
    assert not spec.supports()["migrations"]["transactional_ddl"]
    with pytest.raises(ValueError, match="no migration provider"):
        spec.migration_provider()
    _, sessions = spec.build()

    probe.publish(None, b"initial")
    etag, _ = probe.image()
    with pytest.raises((ClientError, OSError)) as creation_conflict:
        probe.publish(None, b"duplicate")
    assert _precondition_failed(creation_conflict.value)
    probe.publish(etag, b"winner")
    with pytest.raises((ClientError, OSError)) as stale:
        probe.publish(etag, b"stale")
    assert _precondition_failed(stale.value)
    assert sessions().get_object(_KEY) == b"winner"


def _precondition_failed(error):
    if isinstance(error, ClientError):
        return error.response["ResponseMetadata"]["HTTPStatusCode"] == 412
    # S3FS translates the botocore failure and chains the original response.
    return isinstance(error.__cause__, ClientError) and _precondition_failed(
        error.__cause__
    )


def test_conditional_catalog_shared_lifecycle_probe(store, tmp_path):
    spec, _, _, _ = store
    probe = ConditionalCatalogProbe(store, tmp_path)
    _, sessions = spec.build()

    def verify_visible(extra):
        tag, image = probe.image()
        if tag is None:
            return
        assert sessions().get_object(_KEY) == image
        with probe.inspect() as (db, _):
            exists = db.execute(
                "SELECT count(*) FROM sqlite_master WHERE name = 'migration_extra'"
            ).fetchone()[0]
            assert bool(exists) == extra

    assert_transactional_migration_lifecycle(probe, verify_artifact=verify_visible)


def test_abandoned_lock_is_a_provider_blocker(store, tmp_path):
    _, client, bucket, put = store
    probe = ConditionalCatalogProbe(store, tmp_path)
    probe.publish(None, b"committed")
    put(Bucket=bucket, Key=_LOCK, Body=b"abandoned", IfNoneMatch="*")
    with pytest.raises(LockError, match="publication already locked"):
        with probe.transaction():
            pytest.fail("a second writer started planning with an abandoned lock")
    assert probe.image()[1] == b"committed"
    assert client.head_object(Bucket=bucket, Key=_LOCK)["ContentLength"] == 9
