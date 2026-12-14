"""Verify single-object publication on an opt-in disposable S3-compatible service."""

import os
from contextlib import contextmanager
from uuid import uuid4

import boto3
import pytest
from botocore.exceptions import ClientError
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
            import s3fs

            register_s3fs()
            fs = s3fs.S3FileSystem(
                key=access,
                secret=secret,
                endpoint_url=endpoint,
                client_kwargs={"region_name": "us-east-1"},
                skip_instance_cache=True,
            )
            config = {"fs": fs}

            def put(**kwargs):
                return fs.call_s3("put_object", **kwargs)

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


def _configured(spec):
    return EngineSpec.from_any(
        {
            **spec.mapping,
            "kind": spec.kind,
            "publication_key": "published",
        }
    )


def test_registered_publication_lifecycle_and_normal_reads(store):
    from dataclasses import replace

    from tigrbl_migrations import (
        DatabaseObject,
        Migration,
        MigrationExecutor,
        StorageComposition,
        StorageManifest,
    )
    from tigrbl_migrations.errors import ExecutionError

    default, _, _, _ = store
    spec = _configured(default)
    flags = spec.supports()["migrations"]
    assert flags["transaction_mode"] == "versioned"
    assert flags["upgrade"] and flags["downgrade"] and flags["rollback_on_failure"]
    assert (
        flags["transactional_ddl"]
        and not flags["online_backfill"]
        and not flags["cutover_barrier"]
    )

    provider = spec.migration_provider()
    assert_transactional_migration_lifecycle(
        EngineSpec.from_any(
            {**spec.mapping, "publication_key": "lifecycle"}
        ).migration_provider()
    )

    _, sessions = spec.build()
    root = "test.s3.objects"
    manifest = StorageManifest(
        manifest_version="1.0.0",
        component_id=root,
        distribution="test-s3",
        import_root="test_s3",
        schema_contract="1.0.0",
        migration_head="objects-1",
        migrations_package="test_s3.migrations",
        objects=(DatabaseObject("table:objects", "table", "objects"),),
    )
    base = StorageComposition.from_manifests(manifest)
    head = StorageComposition.from_manifests(
        replace(manifest, migration_head="objects-2")
    )
    fault = True

    def create(db):
        db.execute("CREATE TABLE objects (key TEXT PRIMARY KEY, value BLOB NOT NULL)")
        db.execute("INSERT INTO objects VALUES (?, ?)", ("nested/key", b"old"))

    def change(db):
        db.execute("ALTER TABLE objects ADD COLUMN generation")
        db.execute("UPDATE objects SET value=?, generation=2", (b"new",))
        assert sessions().get_object("nested/key") == b"old"
        if fault:
            raise RuntimeError("injected publication failure")

    def reverse(db):
        db.execute("ALTER TABLE objects DROP COLUMN generation")
        db.execute("UPDATE objects SET value=?", (b"old",))

    first = Migration("objects-1", root, upgrade=create)
    second = Migration(
        "objects-2",
        root,
        parents=("objects-1",),
        upgrade=change,
        reversible=True,
        downgrade=reverse,
    )
    versions = {root: "1.0.0"}
    MigrationExecutor(provider, base, (first,), versions).upgrade(
        acknowledge_forward_only=True
    )
    pinned = sessions()
    assert pinned.get_object("nested/key") == b"old"
    executor = MigrationExecutor(provider, head, (first, second), versions)
    with pytest.raises(ExecutionError) as failed:
        executor.upgrade()
    assert isinstance(failed.value.__cause__, RuntimeError)
    assert executor.rollback(failed.value.execution_id) == "rolled_back"
    assert sessions().get_object("nested/key") == b"old"

    fault = False
    executor.upgrade()
    session = sessions()
    assert session.list_objects("nested") == ["nested/key"]
    assert session.get_object("nested/key") == b"new"
    assert pinned.get_object("nested/key") == b"old"
    with pytest.raises(RuntimeError, match="read-only"):
        session.put_object("other", b"")
    executor.downgrade(base)
    assert sessions().get_object("nested/key") == b"old"
    executor.upgrade()
    assert sessions().get_object("nested/key") == b"new"


def test_abandoned_lease_recovers_and_fences_stale_publisher(store):
    from time import monotonic, sleep

    default, _, _, _ = store
    spec = _configured(default)
    stale = spec.migration_provider()
    stale.lease_seconds = 1
    with stale.transaction() as db:
        db.execute("CREATE TABLE objects (key TEXT PRIMARY KEY, value BLOB NOT NULL)")
        db.execute("INSERT INTO objects VALUES (?, ?)", ("key", b"committed"))
    owned = stale._acquire()
    old_tag, current, _ = stale._read()
    assert current.fence == owned.fence
    deadline = monotonic() + 6
    while monotonic() < deadline:
        _, _, server_time = stale._read()
        if server_time >= owned.expires:
            break
        sleep(0.04)
    else:
        pytest.fail("lease did not expire according to the object store")
    successor = spec.migration_provider()
    with successor.transaction() as db:
        db.execute("UPDATE objects SET value=?", (b"successor",))
    before = successor._read()
    assert before[1].fence == owned.fence + 1
    with pytest.raises(LockError, match="writer fence"):
        stale._commit(owned, owned.image)
    with pytest.raises(LockError, match="generation changed"):
        stale._write(old_tag, owned)
    stale._release(owned)
    assert successor._read()[:2] == before[:2]
    assert spec.build()[1]().get_object("key") == b"successor"


@pytest.mark.parametrize("kind", ["s3", "s3fs"])
def test_publication_uses_the_selected_native_session(kind, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    from botocore.session import get_session
    from tigrbl_engine_s3 import S3Session
    from tigrbl_engine_s3fs import S3FSSession
    from tigrbl_migrations.publication.s3 import S3MigrationProvider

    model = get_session().get_service_model("s3")
    client = Mock()
    client.meta.service_model = model
    if kind == "s3":
        register_s3()
        native = S3Session
        options = {"client": client}
    else:
        register_s3fs()
        native = S3FSSession
        fs = SimpleNamespace(call_s3=Mock(), asynchronous=False, loop=None)
        options = {"fs": fs}
        monkeypatch.setattr(
            "tigrbl_migrations.publication.s3fs.sync", lambda loop, operation: model
        )

    mapping = {"kind": kind, "bucket": "catalog", **options}
    _, direct = EngineSpec.from_any(mapping).build()
    assert type(direct()) is native
    spec = EngineSpec.from_any({**mapping, "publication_key": "current"})
    assert isinstance(spec.migration_provider(), S3MigrationProvider)
    snapshots = Mock(side_effect=[{"a": b"first"}, {"a": b"second"}])
    monkeypatch.setattr(S3MigrationProvider, "snapshot", lambda self: snapshots())
    _, factory = spec.build()
    first = factory()
    assert isinstance(first, native)
    assert first.read_only
    assert first.get_object("a") == b"first"
    assert factory().get_object("a") == b"second"
    assert first.get_object("a") == b"first"
    with pytest.raises(RuntimeError, match="read-only"):
        first.put_object("a", b"changed")
