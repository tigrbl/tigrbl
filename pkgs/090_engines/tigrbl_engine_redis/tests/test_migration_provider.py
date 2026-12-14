"""Lifecycle proof for standalone Redis catalog publication."""

import argparse
import asyncio
import json
import os
import sys
from dataclasses import replace
from time import monotonic, sleep
from types import SimpleNamespace
from uuid import uuid4

import fakeredis
import pytest
from redis.exceptions import ConnectionError
from tigrbl_core._spec.engine_session_spec import EngineSessionSpec
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_redis import RedisSession, register
from tigrbl_migrations import (
    DatabaseObject,
    Migration,
    MigrationExecutor,
    StorageComposition,
    StorageManifest,
)
from tigrbl_migrations.cli import configure, execute
from tigrbl_migrations.errors import LockError
from tigrbl_migrations.publication.redis import RedisPublication
from tigrbl_migrations.testing import assert_transactional_migration_lifecycle


@pytest.fixture(params=("fake", "redis"))
def publication(request, monkeypatch):
    url = os.environ.get("TIGRBL_TEST_REDIS_URL")
    if request.param == "redis":
        if not url:
            pytest.skip(
                "set TIGRBL_TEST_REDIS_URL to a disposable standalone Redis server"
            )
    else:
        server = fakeredis.FakeServer()
        monkeypatch.setattr(
            RedisPublication, "connect", lambda _: fakeredis.FakeRedis(server=server)
        )
        url = "redis://localhost"

    register()
    spec = EngineSpec.from_any(
        {
            "kind": "redis",
            "url": url,
            "publication_namespace": "test:" + uuid4().hex,
        }
    )
    provider = spec.migration_provider()
    try:
        yield spec, provider
    finally:
        with provider.publication.connect() as client:
            client.delete(provider.state_key, provider.lock_key)


def test_direct_redis_does_not_claim_migration_capabilities():
    register()
    direct = EngineSpec.from_any({"kind": "redis", "url": "redis://localhost"})
    assert not direct.supports()["migrations"]["transactional_ddl"]
    assert isinstance(direct.build()[1](), RedisSession)
    with pytest.raises(ValueError, match="publication_namespace"):
        direct.migration_provider()

    invalid = EngineSpec.from_any(
        {
            "kind": "redis",
            "url": "redis://localhost",
            "publication_namespace": "{foreign-slot}",
        }
    )
    assert not invalid.supports()["migrations"]["transactional_ddl"]
    with pytest.raises(ValueError, match="publication_namespace"):
        invalid.build()


def test_redis_shared_lifecycle(publication):
    spec, provider = publication
    flags = spec.supports()["migrations"]
    assert flags["upgrade"] and flags["downgrade"] and flags["rollback_on_failure"]
    assert flags["transactional_ddl"] and flags["transaction_mode"] == "versioned"
    assert not flags["online_backfill"] and not flags["cutover_barrier"]
    assert_transactional_migration_lifecycle(provider)


def test_redis_lease_renews_and_excludes_competing_writer(publication):
    _, provider = publication
    provider._lease_ms = 600
    competitor = provider.publication.provider()
    competitor._lock_timeout = 0
    with provider.transaction() as db, provider.publication.connect() as client:
        token = client.get(provider.lock_key)
        start = monotonic()
        while monotonic() - start < 0.8:
            assert client.get(provider.lock_key) == token
            sleep(0.03)
        with pytest.raises(LockError, match="locked"):
            with competitor.transaction():
                pytest.fail("competing writer started planning")
        db.execute("CREATE TABLE records (key TEXT PRIMARY KEY, value BLOB)")
    with competitor.transaction() as db:
        db.execute("INSERT INTO records VALUES ('one', 'committed')")
    assert provider.snapshot() == {b"one": b"committed"}


def test_redis_rejects_stale_writer_without_releasing_successor_ownership(publication):
    _, provider = publication
    with provider.transaction() as db:
        db.execute("CREATE TABLE records (key TEXT PRIMARY KEY, value BLOB)")
        db.execute("INSERT INTO records VALUES ('k', 'before')")
    with provider.publication.connect() as client:
        with pytest.raises(LockError, match="lost its lock"):
            with provider.transaction() as db:
                db.execute("UPDATE records SET value='discarded'")
                client.set(provider.lock_key, b"successor", px=10_000)
        assert client.get(provider.lock_key) == b"successor"
    assert provider.snapshot() == {b"k": b"before"}


def test_redis_cli_uses_published_session_and_recovers_failed_projection(
    publication, monkeypatch, capsys
):
    spec, _ = publication
    _, sessions = spec.build()
    component = "test.redis.catalog"
    first_manifest = StorageManifest(
        manifest_version="1.0.0",
        component_id=component,
        distribution="test-redis",
        import_root="test_redis",
        schema_contract="1.0.0",
        migration_head="one",
        migrations_package="test_redis.migrations",
        objects=(DatabaseObject("table:records", "table", "records"),),
    )
    baseline = StorageComposition.from_manifests(first_manifest)
    head = StorageComposition.from_manifests(
        replace(first_manifest, migration_head="two")
    )
    fault = True

    def create(db):
        db.execute("CREATE TABLE records (key TEXT PRIMARY KEY, value BLOB)")
        db.execute("INSERT INTO records VALUES ('k', 'before')")

    def upgrade(db):
        db.execute("ALTER TABLE records ADD COLUMN revision")
        db.execute(
            "UPDATE records SET value=?, revision=2", (7 if fault else b"\x00new",)
        )
        assert asyncio.run(sessions().get(None, "k")) == b"before"

    def downgrade(db):
        db.execute("ALTER TABLE records DROP COLUMN revision")
        db.execute("UPDATE records SET value='before'")

    first = Migration("one", component, upgrade=create)
    second = Migration(
        "two",
        component,
        parents=("one",),
        upgrade=upgrade,
        reversible=True,
        downgrade=downgrade,
    )
    versions = {component: "1.0.0"}
    fixture_module = "redis_migration_cli_fixture"
    monkeypatch.setitem(
        sys.modules,
        fixture_module,
        SimpleNamespace(
            initial=lambda: MigrationExecutor(
                spec.migration_provider(), baseline, (first,), versions
            ),
            executor=lambda: MigrationExecutor(
                spec.migration_provider(), head, (first, second), versions
            ),
            baseline=baseline,
        ),
    )
    parser = argparse.ArgumentParser()
    configure(parser)

    def run(*command, factory="executor", code=0):
        args = parser.parse_args(
            ["--executor", f"{fixture_module}:{factory}", *command]
        )
        assert execute(args) == code
        captured = capsys.readouterr()
        return json.loads(captured.out) if not code else captured.err

    run("upgrade", "--acknowledge-forward-only", factory="initial")
    pinned = sessions()
    assert asyncio.run(pinned.get(None, "k")) == b"before"
    assert "failed" in run("upgrade", code=1)
    status = run("status")
    assert status["applied_revisions"] == ["one"]
    execution = status["incomplete_executions"][0]["execution_id"]
    assert run("rollback", "--execution", execution)["outcome"] == "rolled_back"
    fault = False
    assert run("upgrade")["revisions"] == ["two"]
    current = sessions()
    assert asyncio.run(current.execute(("GET", b"k"))) == b"\x00new"
    assert asyncio.run(pinned.get(None, "k")) == b"before"
    current.apply_spec(EngineSessionSpec(read_only=False))
    with pytest.raises(RuntimeError, match="read-only"):
        current.add(("k", b"unsafe"))
    with pytest.raises(ValueError, match="only support GET"):
        asyncio.run(current.execute(("SET", "k", b"unsafe")))
    assert run("downgrade", "--to", f"{fixture_module}:baseline")["revisions"] == [
        "two"
    ]
    assert asyncio.run(sessions().get(None, "k")) == b"before"
    assert asyncio.run(current.get(None, "k")) == b"\x00new"
    connect = RedisPublication.connect
    publications = 0

    def lose_commit_ack(config):
        client = connect(config)
        evaluate = client.eval

        def evaluate_with_lost_ack(script, count, *args):
            nonlocal publications
            result = evaluate(script, count, *args)
            if count == 2:
                publications += 1
                if publications == 2:
                    raise ConnectionError("lost reply after publication")
            return result

        client.eval = evaluate_with_lost_ack
        return client

    monkeypatch.setattr(RedisPublication, "connect", lose_commit_ack)
    failure = run("upgrade", code=1)
    assert "failed" in failure
    with spec.migration_provider().inspect() as (db, _):
        execution = db.execute(
            "SELECT execution_id FROM tigrbl_migration_executions WHERE outcome = 'committed' "
            "ORDER BY rowid DESC LIMIT 1"
        ).fetchone()[0]
    assert run("rollback", "--execution", execution)["outcome"] == "committed"
    assert asyncio.run(sessions().get(None, "k")) == b"\x00new"
    assert run("status") == {
        "applied_revisions": ["one", "two"],
        "incomplete_executions": [],
    }
