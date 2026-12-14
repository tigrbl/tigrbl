"""Real-server proofs for the registry-built MariaDB publication provider."""

import asyncio
import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError, InvalidRequestError
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_mariadb import register
from tigrbl_migrations.composition import StorageComposition
from tigrbl_migrations.errors import ExecutionError, LockError
from tigrbl_migrations.execution import MigrationExecutor
from tigrbl_migrations.manifests import DatabaseObject, StorageManifest
from tigrbl_migrations.migration import Migration
from tigrbl_migrations.publication.mariadb._generation import UnsupportedCatalog
from tigrbl_migrations.testing import assert_transactional_migration_lifecycle


@pytest.fixture
def publication():
    dsn = os.environ.get("TIGRBL_MIGRATIONS_TEST_MARIADB_DSN")
    if not dsn or os.environ.get("TIGRBL_TEST_MARIADB_DISPOSABLE") != "1":
        pytest.skip("requires an explicitly disposable MariaDB 11.4 server")
    register()
    root = create_engine(dsn, hide_parameters=True)
    nonce = uuid4().hex
    name, user, password = f"tgauthority{nonce}", f"tgreader{nonce}", uuid4().hex
    url = make_url(dsn).set(database=name)
    reader_url = url.set(username=user, password=password)
    provider = engine = None
    try:
        with root.begin() as db:
            assert "11.4." in db.exec_driver_sql("SELECT VERSION()").scalar_one()
            db.exec_driver_sql(f"CREATE DATABASE {name}")
            db.exec_driver_sql(
                "CREATE USER %s@%s IDENTIFIED BY %s", (user, "%", password)
            )
            db.exec_driver_sql(f"GRANT SELECT ON {name}.* TO %s@%s", (user, "%"))
        spec = EngineSpec.from_any(
            {
                "kind": "mariadb",
                "dsn": url.render_as_string(hide_password=False),
                "publication_reader_dsn": reader_url.render_as_string(
                    hide_password=False
                ),
            }
        )
        provider = spec.migration_provider()
        engine, factory = spec.build()
        yield spec, provider, factory
    finally:
        if engine is not None:
            engine.dispose()
        if provider is not None:
            provider.reader.dispose()
            provider.admin.dispose()
        with root.begin() as db:
            tables = db.exec_driver_sql(
                "SELECT 1 FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA=%s AND TABLE_NAME='tigrbl_catalog_generations'",
                (name,),
            ).scalar_one_or_none()
            if tables:
                generations = (
                    db.exec_driver_sql(
                        f"SELECT name FROM {name}.tigrbl_catalog_generations"
                    )
                    .scalars()
                    .all()
                )
                for generation in generations:
                    assert generation.startswith("tigrblgen") and generation.isalnum()
                    db.exec_driver_sql(f"DROP DATABASE IF EXISTS {generation}")
            db.exec_driver_sql("DROP USER IF EXISTS %s@%s", (user, "%"))
            db.exec_driver_sql(f"DROP DATABASE IF EXISTS {name}")
        root.dispose()


def query(session, sql):
    return asyncio.run(session.execute(text(sql))).all()


def read(factory, sql):
    session = factory()
    try:
        return query(session, sql)
    finally:
        asyncio.run(session.close())


@pytest.mark.parametrize("kind", ["mariadb", "mysql"])
def test_direct_migration_flags_remain_unsupported(kind):
    register()
    spec = EngineSpec.from_any({"kind": kind})
    assert spec.supports()["migrations"]["transaction_mode"] is None
    assert not spec.supports()["migrations"]["transactional_ddl"]
    with pytest.raises(ValueError, match="no migration provider"):
        spec.migration_provider()


def test_registered_lifecycle_and_live_snapshots(publication):
    spec, provider, factory = publication
    options = spec.supports()["migrations"]
    assert options == {
        "protocol_version": 1,
        "upgrade": True,
        "downgrade": True,
        "rollback_on_failure": True,
        "transactional_ddl": True,
        "transaction_mode": "versioned",
        "online_backfill": False,
        "cutover_barrier": False,
    }
    mysql = EngineSpec.from_any({**spec.mapping, "kind": "mysql"})
    assert not mysql.supports()["migrations"]["transactional_ddl"]
    with pytest.raises(ValueError, match="no migration provider"):
        mysql.migration_provider()

    def verify(extra):
        assert (("migration_extra",) in read(factory, "SHOW TABLES")) == extra
        if extra:
            assert read(factory, "SELECT id FROM migration_extra") == [(1,)]
            assert {
                row[0]
                for row in read(
                    factory, "SELECT revision FROM tigrbl_schema_migrations"
                )
            } == {"base", "head"}
        reader = factory()
        try:
            assert reader.read_only
            with pytest.raises(DBAPIError):
                query(reader, "CREATE TABLE forbidden (id INTEGER)")
        finally:
            asyncio.run(reader.close())

    assert_transactional_migration_lifecycle(provider, verify_artifact=verify)


def test_unsupported_catalog_stays_unpublished(publication):
    _, provider, factory = publication
    with provider.transaction() as db:
        db.exec_driver_sql("CREATE TABLE valid (id INTEGER PRIMARY KEY)")
    with pytest.raises(UnsupportedCatalog):
        with provider.transaction() as db:
            db.exec_driver_sql("CREATE VIEW rejected AS SELECT id FROM valid")
    assert read(factory, "SHOW TABLES") == [("valid",)]


def test_writer_disconnect_rolls_back_pointer_and_releases_fence(
    publication, monkeypatch
):
    _, provider, factory = publication
    with provider.transaction() as db:
        db.exec_driver_sql("CREATE TABLE stable (id INTEGER PRIMARY KEY)")
    publish = provider._publish

    def disconnect(authority, revision, previous, candidate):
        publish(authority, revision, previous, candidate)
        thread = authority.exec_driver_sql("SELECT CONNECTION_ID()").scalar_one()
        with provider.admin.begin() as db:
            db.exec_driver_sql(f"KILL CONNECTION {int(thread)}")
        assert read(factory, "SHOW TABLES") == [("stable",)]

    with monkeypatch.context() as scoped:
        scoped.setattr(provider, "_publish", disconnect)
        with pytest.raises(DBAPIError):
            with provider.transaction() as db:
                db.exec_driver_sql("CREATE TABLE interrupted (id INTEGER PRIMARY KEY)")
    with provider.transaction() as db:
        db.exec_driver_sql("CREATE TABLE recovered (id INTEGER PRIMARY KEY)")
    assert set(read(factory, "SHOW TABLES")) == {("stable",), ("recovered",)}
    with provider.admin.begin() as db:
        revision, name = provider._head(db, lock=True)
        assert revision == 2
        with pytest.raises(LockError):
            publish(db, revision - 1, name, "stale")
    assert len(provider.collect(retain=1)) == 1


def test_commit_ack_loss_and_bounded_retention(publication, monkeypatch):
    _, provider, factory = publication
    with provider.transaction() as db:
        db.exec_driver_sql("CREATE TABLE records (id INTEGER PRIMARY KEY)")
        db.exec_driver_sql("INSERT INTO records VALUES (1)")
    pinned = factory()
    try:
        assert query(pinned, "SELECT id FROM records") == [(1,)]
        asyncio.run(pinned.commit())
        commit = provider._commit_publication

        def lose_response(*args):
            commit(*args)
            raise ConnectionError("publication acknowledgment lost")

        with monkeypatch.context() as scoped:
            scoped.setattr(provider, "_commit_publication", lose_response)
            with pytest.raises(ConnectionError, match="acknowledgment"):
                with provider.transaction() as db:
                    db.exec_driver_sql("INSERT INTO records VALUES (2)")

        assert read(factory, "SELECT id FROM records ORDER BY id") == [(1,), (2,)]
        with provider.transaction() as db:
            db.exec_driver_sql("INSERT INTO records VALUES (3)")
        assert provider.collect(limit=2, retain=1) == ()
        assert query(pinned, "SELECT id FROM records") == [(1,)]
        asyncio.run(pinned.commit())
        assert read(factory, "SELECT id FROM records ORDER BY id") == [(1,), (2,), (3,)]
    finally:
        asyncio.run(pinned.close())

    with pytest.raises(InvalidRequestError, match="permanently closed"):
        query(pinned, "SELECT id FROM records")

    drop = provider._drop_generation

    def lose_cleanup_response(name):
        drop(name)
        raise ConnectionError("cleanup acknowledgment lost")

    with monkeypatch.context() as scoped:
        scoped.setattr(provider, "_drop_generation", lose_cleanup_response)
        with pytest.raises(ConnectionError, match="cleanup acknowledgment"):
            provider.collect(limit=1, retain=1)
    assert len(provider.collect(limit=1, retain=1)) == 1
    assert provider.collect(limit=1, retain=1) == ()
    assert len(provider.collect(limit=1, retain=0)) == 1
    assert provider.collect(limit=1, retain=0) == ()
    assert read(factory, "SELECT id FROM records ORDER BY id") == [(1,), (2,), (3,)]


def test_executor_reconciles_lost_commit_response(publication, monkeypatch):
    _, provider, factory = publication
    manifest = StorageManifest(
        manifest_version="1.0.0",
        component_id="test.mariadb",
        distribution="mariadb-proof",
        import_root="mariadb_proof",
        schema_contract="1.0.0",
        migration_head="base",
        migrations_package="mariadb_proof.migrations",
        objects=(DatabaseObject("table:records", "table", "records"),),
    )

    def upgrade(db):
        db.exec_driver_sql("CREATE TABLE records (id INTEGER PRIMARY KEY)")
        db.exec_driver_sql("INSERT INTO records VALUES (7)")

    executor = MigrationExecutor(
        provider,
        StorageComposition.from_manifests(manifest),
        (Migration("base", manifest.component_id, upgrade=upgrade),),
        {manifest.component_id: "1.0.0"},
    )
    commit = provider._commit_publication

    def lose_second_response(authority, revision, previous, candidate):
        commit(authority, revision, previous, candidate)
        if revision == 1:
            raise ConnectionError("publication acknowledgment lost")

    with monkeypatch.context() as scoped:
        scoped.setattr(provider, "_commit_publication", lose_second_response)
        with pytest.raises(ExecutionError) as failure:
            executor.upgrade(acknowledge_forward_only=True)
        assert isinstance(failure.value.__cause__, ConnectionError)
    assert executor.status() == {
        "applied_revisions": ["base"],
        "incomplete_executions": [],
    }
    assert executor.rollback(failure.value.execution_id) == "committed"
    assert read(factory, "SELECT id FROM records") == [(7,)]
    assert read(factory, "SELECT physical_name FROM tigrbl_schema_ownership") == [
        ("records",)
    ]


def test_versioned_reader_releases_pin_without_native_ddl(monkeypatch):
    from contextlib import contextmanager

    from tigrbl_engine_mariadb.session import MariaDBSession
    from tigrbl_migrations.publication.mariadb._publication import MariaDBPublication

    pins = []

    @contextmanager
    def pin(self):
        pins.append("generation_one")
        try:
            yield 1, pins[0]
        finally:
            pins.pop()

    monkeypatch.setattr(MariaDBPublication, "_pin", pin)
    register()
    spec = EngineSpec.from_any(
        {
            "kind": "mariadb",
            "dsn": "mysql+pymysql://writer@localhost/catalog",
            "publication_reader_dsn": "mysql+pymysql://reader@localhost/catalog",
        }
    )
    assert spec.supports()["migrations"]["transaction_mode"] == "versioned"
    engine, factory = spec.build()
    try:
        reader = factory()
        assert isinstance(reader, MariaDBSession)
        assert reader.read_only
        assert pins == ["generation_one"]
        asyncio.run(reader.close())
        assert not pins
    finally:
        engine.dispose()
