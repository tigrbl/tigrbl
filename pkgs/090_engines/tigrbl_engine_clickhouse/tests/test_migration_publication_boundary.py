"""Real server boundaries for ClickHouse migration publication."""

import os
from contextlib import asynccontextmanager
from uuid import uuid4

import pytest
from clickhouse_connect.driver.exceptions import DatabaseError
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_clickhouse import register


@pytest.fixture
def clickhouse():
    port = os.environ.get("TIGRBL_TEST_CLICKHOUSE_PORT")
    if not port or os.environ.get("TIGRBL_TEST_CLICKHOUSE_DISPOSABLE") != "1":
        pytest.skip("requires an explicitly disposable loopback ClickHouse server")
    register()
    return {
        "kind": "clickhouse",
        "host": "127.0.0.1",
        "port": int(port),
        "username": os.environ.get("TIGRBL_TEST_CLICKHOUSE_USER", "default"),
        "password": os.environ.get("TIGRBL_TEST_CLICKHOUSE_PASSWORD", ""),
    }


@asynccontextmanager
async def registry_session(mapping, database="default"):
    spec = EngineSpec.from_any({**mapping, "database": database})
    assert not spec.supports()["migrations"]["transactional_ddl"]
    with pytest.raises(ValueError, match="no migration provider"):
        spec.migration_provider()
    _, factory = spec.build()
    session = factory()
    try:
        yield session
    finally:
        await session.close()


@pytest.mark.asyncio
async def test_registry_rollback_keeps_cross_session_ddl_and_rows(clickhouse):
    name = f"tg_native_{uuid4().hex}"
    async with registry_session(clickhouse) as admin:
        await admin.execute(f"CREATE DATABASE {name} ENGINE = Atomic")
        try:
            async with (
                registry_session(clickhouse, name) as writer,
                registry_session(clickhouse, name) as reader,
            ):
                await writer.begin()
                assert writer.transaction_id is None
                await writer.execute(
                    "CREATE TABLE sample (id UInt64) ENGINE=MergeTree ORDER BY id"
                )
                await writer.execute("INSERT INTO sample VALUES (10)")
                assert await reader.execute("SELECT id FROM sample") == [(10,)]
                await writer.rollback()
                assert await reader.execute("SHOW TABLES") == [("sample",)]
                assert await reader.execute("SELECT id FROM sample") == [(10,)]
                await writer.begin()
                await writer.execute("DROP TABLE sample SYNC")
                await writer.rollback()
                assert await reader.execute("SHOW TABLES") == []
        finally:
            await admin.execute(f"DROP DATABASE {name} SYNC")


@pytest.mark.asyncio
async def test_experimental_server_transaction_rejects_ddl(clickhouse):
    async with registry_session(clickhouse) as session:
        session.client.command("BEGIN TRANSACTION")
        try:
            with pytest.raises(
                DatabaseError,
                match="Transactions are not supported for this type of query",
            ):
                await session.execute(
                    f"CREATE TABLE tg_exp_{uuid4().hex} (id UInt64) ENGINE=MergeTree ORDER BY id"
                )
        finally:
            session.client.command("ROLLBACK")


@pytest.mark.asyncio
async def test_multi_table_exchange_can_leave_schema_and_ledger_split(clickhouse):
    name = f"tg_exchange_{uuid4().hex}"
    async with registry_session(clickhouse) as admin:
        await admin.execute(f"CREATE DATABASE {name} ENGINE=Atomic")
        try:
            async with (
                registry_session(clickhouse, name) as writer,
                registry_session(clickhouse, name) as reader,
            ):
                await writer.execute("CREATE TABLE records (id UInt64) ENGINE=Memory")
                await writer.execute(
                    "CREATE TABLE staged_records (id UInt64, label String) ENGINE=Memory"
                )
                await writer.execute(
                    "CREATE TABLE migration_ledger (revision String) ENGINE=Memory"
                )
                await writer.execute("INSERT INTO records VALUES (1)")
                await writer.execute("INSERT INTO staged_records VALUES (2, 'next')")
                await writer.execute("INSERT INTO migration_ledger VALUES ('base')")

                with pytest.raises(DatabaseError, match="UNKNOWN_TABLE|does not exist"):
                    await writer.execute(
                        "EXCHANGE TABLES records AND staged_records, "
                        "migration_ledger AND missing_ledger"
                    )
                assert await reader.execute("SELECT * FROM records") == [(2, "next")]
                assert await reader.execute(
                    "SELECT revision FROM migration_ledger"
                ) == [("base",)]
        finally:
            await admin.execute(f"DROP DATABASE {name} SYNC")


def _read_head(client, path):
    client.sync(path)
    value, stat = client.get(path)
    return value.decode(), stat.version


def _acquire(client, root):
    generation, revision = _read_head(client, f"{root}/head")
    txn = client.transaction()
    txn.create(f"{root}/writer", ephemeral=True)
    txn.set_data(f"{root}/head", generation.encode(), version=revision)
    results = txn.commit()
    assert results[0] is True or results[0] == f"{root}/writer"
    assert results[1].version == revision + 1
    return revision + 1


def _publish(client, root, revision, generation):
    txn = client.transaction()
    txn.check(f"{root}/writer", version=0)
    txn.check(f"{root}/generations/{generation}", version=0)
    txn.set_data(f"{root}/head", generation.encode(), version=revision)
    txn.delete(f"{root}/writer", version=0)
    return txn.commit()


def _pin_head(client, root):
    generation, revision = _read_head(client, f"{root}/head")
    txn = client.transaction()
    txn.check(f"{root}/head", version=revision)
    txn.create(f"{root}/generations/{generation}/reader", ephemeral=True)
    results = txn.commit()
    assert all(not isinstance(result, Exception) for result in results)
    return generation


def _mark_retired(client, root, generation):
    current, revision = _read_head(client, f"{root}/head")
    assert generation != current
    txn = client.transaction()
    txn.check(f"{root}/head", version=revision)
    txn.delete(f"{root}/generations/{generation}")
    txn.create(f"{root}/retiring/{generation}")
    return txn.commit()


async def _stage(admin, name, revision, value, *, extra=False):
    await admin.execute(f"CREATE DATABASE {name} ENGINE=Atomic")
    column = ", label String DEFAULT 'published'" if extra else ""
    await admin.execute(
        f"CREATE TABLE {name}.records (id UInt64{column}) ENGINE=MergeTree ORDER BY id"
    )
    await admin.execute(f"INSERT INTO {name}.records (id) VALUES ({value})")
    await admin.execute(
        f"CREATE TABLE {name}.migration_ledger (revision String) ENGINE=MergeTree ORDER BY revision"
    )
    await admin.execute(f"INSERT INTO {name}.migration_ledger VALUES ('{revision}')")


async def _check(reader, records, revision):
    assert await reader.execute("SELECT * FROM records") == [records]
    assert await reader.execute("SELECT revision FROM migration_ledger") == [
        (revision,)
    ]


@pytest.mark.asyncio
async def test_keeper_fenced_publication_and_reader_retirement_boundary(clickhouse):
    from kazoo.client import KazooClient
    from kazoo.exceptions import BadVersionError, NotEmptyError

    keeper_port = int(os.environ["TIGRBL_TEST_CLICKHOUSE_KEEPER_PORT"])
    root = f"/tigrbl_{uuid4().hex}"
    previous, abandoned, next_generation = [f"tg_gen_{uuid4().hex}" for _ in range(3)]

    def new_client():
        client = KazooClient(hosts=f"127.0.0.1:{keeper_port}", timeout=4)
        clients.append(client)
        client.start(timeout=10)
        return client

    clients = []
    async with registry_session(clickhouse) as admin:
        owner = reader_pin = old_writer = None
        username = f"tg_reader_{uuid4().hex}"
        try:
            owner, reader_pin, old_writer = (new_client() for _ in range(3))
            owner.ensure_path(f"{root}/generations")
            owner.ensure_path(f"{root}/retiring")
            await admin.execute(
                f"CREATE USER {username} IDENTIFIED WITH no_password SETTINGS readonly=1"
            )
            reader_mapping = {**clickhouse, "username": username, "password": ""}
            for name, revision, value in (
                (previous, "base", 1),
                (abandoned, "abandoned", 2),
                (next_generation, "head", 3),
            ):
                await _stage(admin, name, revision, value, extra=name != previous)
                await admin.execute(f"GRANT SELECT ON {name}.* TO {username}")
                owner.create(f"{root}/generations/{name}")
            owner.create(f"{root}/head", previous.encode())
            pinned = _pin_head(reader_pin, root)
            assert pinned == previous
            stale = _acquire(old_writer, root)

            # Close the Keeper writer session before it publishes its candidate.
            old_writer.stop()
            old_writer.close()
            assert _read_head(owner, f"{root}/head")[0] == previous
            current = _acquire(owner, root)
            assert current > stale
            stale_result = _publish(new_client(), root, stale, abandoned)
            assert any(isinstance(result, BadVersionError) for result in stale_result)
            assert _read_head(owner, f"{root}/head")[0] == previous

            async with registry_session(reader_mapping, pinned) as old_reader:
                await _check(old_reader, (1,), "base")

                def publish_with_lost_response():
                    assert all(
                        not isinstance(result, Exception)
                        for result in _publish(owner, root, current, next_generation)
                    )
                    raise ConnectionError("publication acknowledgment lost")

                with pytest.raises(ConnectionError, match="acknowledgment lost"):
                    publish_with_lost_response()
                # Reconcile by reading the durable pointer on an independent session.
                published, after = _read_head(new_client(), f"{root}/head")
                assert (published, after) == (next_generation, current + 1)
                async with registry_session(reader_mapping, published) as new_reader:
                    await _check(new_reader, (3, "published"), "head")
                await _check(old_reader, (1,), "base")
                assert any(
                    isinstance(result, NotEmptyError)
                    for result in _mark_retired(owner, root, previous)
                )
                assert not owner.exists(f"{root}/retiring/{previous}")

                # Losing the independent coordination session leaves the HTTP
                # session alive. A production adapter must couple these lifetimes.
                reader_pin.stop()
                reader_pin.close()
                await _check(old_reader, (1,), "base")
                assert all(
                    not isinstance(result, Exception)
                    for result in _mark_retired(owner, root, previous)
                )
                cleanup = new_client()
                assert cleanup.exists(f"{root}/retiring/{previous}")
                await admin.execute(f"DROP DATABASE IF EXISTS {previous} SYNC")
                await admin.execute(f"DROP DATABASE IF EXISTS {previous} SYNC")
                cleanup.delete(f"{root}/retiring/{previous}")
                with pytest.raises(
                    DatabaseError, match="UNKNOWN_DATABASE|UNKNOWN_TABLE|does not exist"
                ):
                    await old_reader.execute("SELECT * FROM records")
            assert _read_head(cleanup, f"{root}/head")[0] == next_generation
        finally:
            if owner is not None and owner.connected:
                owner.delete(root, recursive=True)
            for client in clients:
                client.stop()
                client.close()
            for name in (previous, abandoned, next_generation):
                await admin.execute(f"DROP DATABASE IF EXISTS {name} SYNC")
            await admin.execute(f"DROP USER IF EXISTS {username}")


@pytest.mark.asyncio
async def test_registry_reader_loses_admission_without_releasing_in_flight_query(
    clickhouse,
):
    import asyncio

    from kazoo.client import KazooClient
    from kazoo.exceptions import NotEmptyError
    from tigrbl_migrations.publication.clickhouse._publication_reader import (
        PublicationPinError,
    )

    keeper_port = int(os.environ["TIGRBL_TEST_CLICKHOUSE_KEEPER_PORT"])
    keeper_host = f"127.0.0.1:{keeper_port}"
    root, old, new = (f"tg_{uuid4().hex}" for _ in range(3))
    root = "/" + root
    username = f"tg_reader_{uuid4().hex}"
    keeper = KazooClient(hosts=keeper_host, timeout=5)
    keeper.start(timeout=5)
    async with registry_session(clickhouse) as admin:
        try:
            keeper.ensure_path(f"{root}/generations")
            keeper.ensure_path(f"{root}/retiring")
            await admin.execute(
                f"CREATE USER {username} IDENTIFIED WITH no_password SETTINGS readonly=1"
            )
            for generation in (old, new):
                await _stage(admin, generation, "base", 1)
                await admin.execute(f"GRANT SELECT ON {generation}.* TO {username}")
                keeper.create(f"{root}/generations/{generation}")
            keeper.create(f"{root}/head", old.encode())
            mapping = {
                **clickhouse,
                "username": username,
                "password": "",
                "publication_keeper_hosts": keeper_host,
                "publication_keeper_path": root,
            }
            async with registry_session(mapping) as reader:
                assert reader.read_only
                assert not hasattr(reader, "client")
                with pytest.raises(TypeError, match="SQL string"):
                    await reader.execute(lambda driver: driver)
                assert await reader.execute("SELECT currentDatabase()") == [(old,)]
                assert len(keeper.get_children(f"{root}/generations/{old}")) == 1
                fence = _acquire(keeper, root)
                assert all(
                    not isinstance(result, Exception)
                    for result in _publish(keeper, root, fence, new)
                )
                async with registry_session(mapping) as new_reader:
                    assert await new_reader.execute("SELECT currentDatabase()") == [
                        (new,)
                    ]
                    # The pin exists only in Keeper. An independent expiry
                    # must also deny admission on a connected client.
                    keeper.delete(new_reader._pin)
                    assert new_reader._keeper.connected
                    with pytest.raises(PublicationPinError, match="authorize a read"):
                        await new_reader.execute("SELECT id FROM records")

                token = uuid4().hex
                query = f"SELECT id, sleep(2) FROM records WHERE id=1 /* {token} */"
                running = asyncio.create_task(
                    asyncio.to_thread(asyncio.run, reader.execute(query))
                )
                try:
                    for _ in range(50):
                        active = await admin.execute(
                            "SELECT count() FROM system.processes WHERE query_id != currentQueryID() "
                            f"AND position(query, '{token}') > 0"
                        )
                        if active == [(1,)]:
                            break
                        await asyncio.sleep(0.025)
                    else:
                        pytest.fail(
                            "ClickHouse did not report the admitted query as in flight"
                        )
                    reader._keeper.stop()
                    children = keeper.get_children(f"{root}/generations/{old}")
                    assert len(children) == 1 and children[0].startswith("operation-")
                    assert any(
                        isinstance(result, NotEmptyError)
                        for result in _mark_retired(keeper, root, old)
                    )
                    assert not running.done()
                finally:
                    assert await running == [(1, 0)]

                with pytest.raises(PublicationPinError, match="authorize a read"):
                    await reader.execute("SELECT id FROM records")
                assert keeper.get_children(f"{root}/generations/{old}") == children
                assert not keeper.exists(f"{root}/retiring/{old}")
                # An unknown marker has no proof of the HTTP outcome.
                orphan = f"{root}/generations/{old}/operation-unknown"
                keeper.create(orphan)

            # Closing reconciles the known-completed read using a fresh
            # Keeper session. The unknown operation still blocks retirement.
            assert keeper.get_children(f"{root}/generations/{old}") == [
                "operation-unknown"
            ]
            assert any(
                isinstance(result, NotEmptyError)
                for result in _mark_retired(keeper, root, old)
            )
        finally:
            if keeper.connected and keeper.exists(root):
                keeper.delete(root, recursive=True)
            keeper.stop()
            keeper.close()
            await admin.execute(f"DROP DATABASE IF EXISTS {old} SYNC")
            await admin.execute(f"DROP DATABASE IF EXISTS {new} SYNC")
            await admin.execute(f"DROP USER IF EXISTS {username}")


@pytest.mark.asyncio
async def test_shared_ledger_ownership_bootstrap_requires_dialect_support(clickhouse):
    from tigrbl_migrations.ledger import MigrationLedger

    name = f"tg_ledger_{uuid4().hex}"
    async with registry_session(clickhouse) as admin:
        await admin.execute(f"CREATE DATABASE {name} ENGINE=Atomic")
        try:
            async with registry_session(clickhouse, name) as stage:

                class ClickHouseLedgerConnection:
                    def execute(self, sql):
                        return stage.client.command(sql)

                with pytest.raises(DatabaseError, match=r"(?s)Code: 62.*UNIQUE"):
                    MigrationLedger(ClickHouseLedgerConnection()).bootstrap()
                assert await stage.execute("SHOW TABLES") == [
                    ("tigrbl_schema_components",),
                    ("tigrbl_schema_migrations",),
                ]
        finally:
            await admin.execute(f"DROP DATABASE {name} SYNC")


def test_shared_lifecycle_with_clickhouse_generation_ledger(clickhouse):
    import asyncio
    import sqlite3
    from contextlib import ExitStack, contextmanager

    from kazoo.client import KazooClient
    from tigrbl_migrations.composition import StorageComposition
    from tigrbl_migrations.errors import LockError
    from tigrbl_migrations.execution import MigrationExecutor
    from tigrbl_migrations.manifests import DatabaseObject, StorageManifest
    from tigrbl_migrations.publication.clickhouse._snapshot_ledger import (
        LEDGER_TABLE,
        open_generation_ledger,
        stage_generation_ledger,
    )
    from tigrbl_migrations.testing import assert_transactional_migration_lifecycle

    keeper_port = int(os.environ["TIGRBL_TEST_CLICKHOUSE_KEEPER_PORT"])
    keeper_host = f"127.0.0.1:{keeper_port}"
    root = f"/tigrbl_{uuid4().hex}"
    username = f"tg_reader_{uuid4().hex}"

    register()

    @contextmanager
    def open_direct(db="default"):
        _, factory = EngineSpec.from_any({**clickhouse, "database": db}).build()
        session = factory()
        try:
            yield session.client
        finally:
            asyncio.run(session.close())

    class PrototypeStage:
        def __init__(self, client):
            self.client = client
            self.ledger = None

        def execute(self, sql):
            if sql.upper().startswith("SELECT "):
                return self.client.query(sql).result_rows
            return self.client.command(sql)

    class GenerationProvider:
        lose_acknowledgment = False

        @staticmethod
        def ledger(stage):
            return stage.ledger

        @contextmanager
        def transaction(self):
            revision = _acquire(keeper, root)
            published = False
            try:
                previous, _ = _read_head(keeper, f"{root}/head")
                next_generation = new_generation()
                with (
                    open_direct(previous) as source,
                    open_direct(next_generation) as destination,
                ):
                    tables = source.query("SHOW TABLES").result_rows
                    for (name,) in tables:
                        if name == LEDGER_TABLE:
                            continue
                        assert name.isidentifier()
                        destination.command(f"CREATE TABLE {name} AS {previous}.{name}")
                        destination.command(
                            f"INSERT INTO {name} SELECT * FROM {previous}.{name}"
                        )
                    stage = PrototypeStage(destination)
                    with open_generation_ledger(
                        source if (LEDGER_TABLE,) in tables else None, stage
                    ) as ledger:
                        stage.ledger = ledger
                        yield stage
                        stage_generation_ledger(destination, ledger)
                assert all(
                    not isinstance(result, Exception)
                    for result in _publish(keeper, root, revision, next_generation)
                )
                published = True
                if self.lose_acknowledgment:
                    self.lose_acknowledgment = False
                    raise ConnectionError("ledger publication acknowledgment lost")
            finally:
                if not published:
                    release = keeper.transaction()
                    release.check(f"{root}/head", version=revision)
                    release.delete(f"{root}/writer", version=0)
                    release.commit()

        @contextmanager
        def inspect(self):
            current, _ = _read_head(keeper, f"{root}/head")
            with open_direct(current) as source:
                tables = {row[0] for row in source.query("SHOW TABLES").result_rows}
                stage = PrototypeStage(source)
                with open_generation_ledger(
                    source if LEDGER_TABLE in tables else None, stage
                ) as ledger:
                    stage.ledger = ledger
                    tables.update(
                        row[0]
                        for row in ledger.connection.execute(
                            "SELECT name FROM sqlite_master WHERE type='table'"
                        )
                    )
                    yield stage, tables

    with ExitStack() as resources:
        keeper = KazooClient(hosts=keeper_host, timeout=5)
        resources.callback(keeper.close)
        resources.callback(keeper.stop)
        keeper.start(timeout=5)
        keeper.ensure_path(f"{root}/generations")
        resources.callback(keeper.delete, root, recursive=True)
        admin = resources.enter_context(open_direct())
        admin.command(
            f"CREATE USER {username} IDENTIFIED WITH no_password SETTINGS readonly=1"
        )
        resources.callback(admin.command, f"DROP USER IF EXISTS {username}")

        def new_generation():
            name = f"tg_ledger_{uuid4().hex}"
            admin.command(f"CREATE DATABASE {name} ENGINE=Atomic")
            resources.callback(admin.command, f"DROP DATABASE IF EXISTS {name} SYNC")
            admin.command(f"GRANT SELECT ON {name}.* TO {username}")
            keeper.create(f"{root}/generations/{name}")
            return name

        keeper.create(f"{root}/head", new_generation().encode())
        provider = GenerationProvider()
        reader_mapping = {
            **clickhouse,
            "username": username,
            "password": "",
            "publication_keeper_hosts": keeper_host,
            "publication_keeper_path": root,
        }

        # READ and ledger checks go through the same registry-built session.
        async def verify_reader(extra):
            async with registry_session(reader_mapping) as reader:
                tables = await reader.execute("SHOW TABLES")
                assert (("migration_extra",) in tables) is extra
                if extra:
                    assert await reader.execute("SELECT id FROM migration_extra") == [
                        (1,)
                    ]
                if (LEDGER_TABLE,) in tables:
                    [(image,)] = await reader.execute(
                        f"SELECT image FROM {LEDGER_TABLE}"
                    )
                    with open_generation_ledger(_ImageReader(image), None) as ledger:
                        assert (
                            "head" in ledger.applied_revisions(bootstrap=False)
                        ) is extra

        class _ImageReader:
            def __init__(self, image):
                self.result_rows = [(image,)]

            def query(self, _sql):
                return self

        assert_transactional_migration_lifecycle(
            provider, verify_artifact=lambda extra: asyncio.run(verify_reader(extra))
        )
        first = StorageManifest(
            manifest_version="1.0.0",
            component_id="test.first",
            distribution="clickhouse-proof",
            import_root="clickhouse_proof",
            schema_contract="1.0.0",
            migration_head="base",
            migrations_package="clickhouse_proof.migrations",
            objects=(DatabaseObject("table:first", "table", "unique_table"),),
        )
        from dataclasses import replace

        second = replace(
            first,
            component_id="test.second",
            objects=(DatabaseObject("table:second", "table", "unique_table"),),
        )
        before, _ = _read_head(keeper, f"{root}/head")
        with pytest.raises(sqlite3.IntegrityError, match="UNIQUE constraint failed"):
            with provider.transaction() as stage:
                stage.ledger.claim_objects(first, revision="base")
                stage.ledger.claim_objects(second, revision="base")
        assert _read_head(keeper, f"{root}/head")[0] == before

        executor = MigrationExecutor(
            provider, StorageComposition.from_manifests(first), (), {}
        )
        with provider.transaction() as stage:
            stage.ledger.begin_execution(
                "abandoned", "upgrade", stage.ledger.snapshot()
            )
        assert executor.status()["incomplete_executions"] == [
            {"execution_id": "abandoned", "direction": "upgrade"}
        ]
        with pytest.raises(LockError, match="pending migration"):
            with provider.transaction() as stage:
                stage.ledger.begin_execution(
                    "other", "downgrade", stage.ledger.snapshot()
                )
        provider.lose_acknowledgment = True
        with pytest.raises(
            ConnectionError, match="ledger publication acknowledgment lost"
        ):
            executor.rollback("abandoned")
        assert executor.rollback("abandoned") == "rolled_back"
        assert executor.status()["incomplete_executions"] == []


@pytest.mark.asyncio
async def test_reconstructs_scoped_generation_without_retiring_unknown_reads(
    clickhouse,
):
    from kazoo.client import KazooClient
    from kazoo.exceptions import NotEmptyError
    from tigrbl_migrations.publication.clickhouse._generation_schema import (
        UnsupportedGenerationSchema,
        reconstruct_generation,
    )
    from tigrbl_migrations.publication.clickhouse._publication_reader import (
        PublicationPinError,
    )

    keeper_host = f"127.0.0.1:{int(os.environ['TIGRBL_TEST_CLICKHOUSE_KEEPER_PORT'])}"
    keeper = KazooClient(hosts=keeper_host, timeout=5)
    root = f"/tigrbl_{uuid4().hex}"
    source, target, unsafe, rejected = (f"tg_gen_{uuid4().hex}" for _ in range(4))
    source_user, target_user, wide_user = (f"tg_reader_{uuid4().hex}" for _ in range(3))
    keeper.start(timeout=5)
    async with registry_session(clickhouse) as admin:
        try:
            keeper.ensure_path(f"{root}/generations")
            keeper.ensure_path(f"{root}/retiring")
            for name in (source, target, unsafe, rejected):
                await admin.execute(f"CREATE DATABASE {name} ENGINE=Atomic")
            for name in (source, target):
                keeper.create(f"{root}/generations/{name}")
            for user in (source_user, target_user, wide_user):
                await admin.execute(
                    f"CREATE USER {user} IDENTIFIED WITH no_password SETTINGS readonly=1"
                )
            for generation, user in (
                (source, source_user),
                (target, target_user),
                (source, wide_user),
                (target, wide_user),
            ):
                await admin.execute(f"GRANT SELECT ON {generation}.* TO {user}")

            await admin.execute(
                f"CREATE TABLE {source}.records (id UInt64, label String DEFAULT 'copied') "
                "ENGINE=MergeTree ORDER BY id"
            )
            await admin.execute(f"INSERT INTO {source}.records (id) VALUES (1)")
            await admin.execute(
                f"CREATE TABLE {unsafe}.a_supported (id UInt64) ENGINE=MergeTree ORDER BY id"
            )
            await admin.execute(
                f"CREATE VIEW {unsafe}.z_unsafe AS SELECT id FROM {source}.records"
            )
            keeper.create(f"{root}/head", source.encode())
            unknown = f"{root}/generations/{source}/operation-unknown"
            keeper.create(unknown)

            def scoped(user, generation):
                return {
                    **clickhouse,
                    "username": user,
                    "password": "",
                    "publication_keeper_hosts": keeper_host,
                    "publication_keeper_path": root,
                    "publication_reader_generation": generation,
                }

            with pytest.raises(
                PublicationPinError, match="exactly one generation SELECT grant"
            ):
                async with registry_session(scoped(wide_user, source)):
                    pytest.fail("A wider database entitlement was accepted")

            async with registry_session(scoped(source_user, source)) as old_reader:
                with pytest.raises(UnsupportedGenerationSchema, match="z_unsafe"):
                    reconstruct_generation(admin.client, unsafe, rejected)
                assert await admin.execute(f"SHOW TABLES FROM {rejected}") == []
                await admin.execute(f"DROP VIEW {unsafe}.z_unsafe")
                await admin.execute(
                    f"ALTER TABLE {unsafe}.a_supported ADD COLUMN label String DEFAULT toString(id)"
                )
                with pytest.raises(UnsupportedGenerationSchema, match="a_supported"):
                    reconstruct_generation(admin.client, unsafe, rejected)
                assert await admin.execute(f"SHOW TABLES FROM {rejected}") == []
                assert _read_head(keeper, f"{root}/head")[0] == source
                assert keeper.exists(unknown)

                reconstruct_generation(admin.client, source, target)
                await admin.execute(f"INSERT INTO {target}.records (id) VALUES (2)")
                fence = _acquire(keeper, root)
                assert all(
                    not isinstance(result, Exception)
                    for result in _publish(keeper, root, fence, target)
                )
                with pytest.raises(
                    PublicationPinError, match="scoped to a different generation"
                ):
                    async with registry_session(scoped(source_user, source)):
                        pytest.fail("A stale generation credential was accepted")

                async with registry_session(scoped(target_user, target)) as reader:
                    assert await reader.execute(
                        "SELECT id, label FROM records ORDER BY id"
                    ) == [
                        (1, "copied"),
                        (2, "copied"),
                    ]
                    with pytest.raises(
                        DatabaseError, match="ACCESS_DENIED|Not enough privileges"
                    ):
                        await reader.execute(
                            f"WITH hidden AS (SELECT id FROM {source}.records) SELECT * FROM hidden"
                        )
                assert await old_reader.execute("SELECT id, label FROM records") == [
                    (1, "copied")
                ]
                with pytest.raises(
                    DatabaseError, match="ACCESS_DENIED|Not enough privileges"
                ):
                    await old_reader.execute(f"SELECT id FROM {target}.records")

            assert keeper.exists(unknown)
            assert any(
                isinstance(result, NotEmptyError)
                for result in _mark_retired(keeper, root, source)
            )
            assert not keeper.exists(f"{root}/retiring/{source}")
        finally:
            if keeper.connected and keeper.exists(root):
                keeper.delete(root, recursive=True)
            keeper.stop()
            keeper.close()
            for generation in (source, target, unsafe, rejected):
                await admin.execute(f"DROP DATABASE IF EXISTS {generation} SYNC")
            for user in (source_user, target_user, wide_user):
                await admin.execute(f"DROP USER IF EXISTS {user}")


@pytest.mark.asyncio
async def test_query_finish_observation_survives_owner_and_never_releases_marker(
    clickhouse,
):
    import asyncio
    import json
    from contextlib import closing
    from http.client import HTTPConnection
    from urllib.parse import urlencode

    from kazoo.client import KazooClient
    from kazoo.exceptions import NotEmptyError
    from tigrbl_migrations.publication.clickhouse._completion_evidence import (
        ReadAdmission,
        observe_query_finish,
    )

    keeper_host = f"127.0.0.1:{int(os.environ['TIGRBL_TEST_CLICKHOUSE_KEEPER_PORT'])}"
    root = f"/tigrbl_{uuid4().hex}"
    generation, successor = (f"tg_gen_{uuid4().hex}" for _ in range(2))
    account = f"tg_reader_{uuid4().hex}"
    keeper = KazooClient(hosts=keeper_host, timeout=5)
    intake = None
    verifier = None
    sql = "SELECT id, sleep(2) FROM records WHERE id=1"
    admission = ReadAdmission.for_query(generation, account, sql)
    marker = admission.marker(root)
    legacy = f"{root}/generations/{generation}/operation-{uuid4().hex}"

    def send(query_id):
        http = HTTPConnection(clickhouse["host"], clickhouse["port"], timeout=6)
        path = "/?" + urlencode(
            {
                "database": generation,
                "query_id": query_id,
                "wait_end_of_query": 1,
            }
        )
        http.request("POST", path, body=sql, headers={"X-ClickHouse-User": account})
        return http

    keeper.start(timeout=5)
    async with registry_session(clickhouse) as admin:
        try:
            for name in (generation, successor):
                await _stage(admin, name, "base", 1)
                keeper.ensure_path(f"{root}/generations/{name}")
            keeper.ensure_path(f"{root}/retiring")
            await admin.execute(
                f"CREATE USER {account} IDENTIFIED WITH no_password "
                "SETTINGS readonly=1, log_queries=1, log_queries_probability=1, "
                "cancel_http_readonly_queries_on_client_close=0"
            )
            await admin.execute(f"GRANT SELECT ON {generation}.* TO {account}")
            keeper.create(f"{root}/head", generation.encode())
            mapping = {
                **clickhouse,
                "username": account,
                "password": "",
                "publication_keeper_hosts": keeper_host,
                "publication_keeper_path": root,
                "publication_reader_generation": generation,
            }

            async with registry_session(mapping) as reader:
                enroll = keeper.transaction()
                enroll.check(reader._pin, version=0)
                enroll.create(marker, admission.payload())
                never = ReadAdmission.for_query(generation, account, sql)
                never_sent = never.marker(root)
                enroll.create(never_sent, never.payload())
                enroll.create(legacy)
                assert all(
                    not isinstance(result, Exception) for result in enroll.commit()
                )
                assert not observe_query_finish(keeper, admin.client, never_sent)
                await admin.execute("SYSTEM FLUSH LOGS query_log")

                intake = send(admission.query_id)
                for _ in range(60):
                    active = admin.client.query(
                        "SELECT count() FROM system.processes WHERE query_id = {query_id:String}",
                        parameters={"query_id": admission.query_id},
                    ).result_rows
                    if active == [(1,)]:
                        break
                    await asyncio.sleep(0.025)
                else:
                    pytest.fail(
                        "ClickHouse did not observe the admitted query in flight"
                    )
                assert not observe_query_finish(keeper, admin.client, marker)
                # The application drops the socket with no HTTP result, then
                # closes its Keeper session and releases the ephemeral pin.
                intake.close()
                intake = None

            verifier = KazooClient(hosts=keeper_host, timeout=5)
            verifier.start(timeout=5)
            for _ in range(50):
                await admin.execute("SYSTEM FLUSH LOGS query_log")
                if observe_query_finish(verifier, admin.client, marker):
                    break
                await asyncio.sleep(0.1)
            else:
                pytest.fail(
                    "ClickHouse did not produce the bound QueryFinish observation"
                )
            verifier.stop()
            verifier.close()
            verifier = None

            durable, _ = keeper.get(marker)
            receipt = json.loads(durable)["query_finish"]
            assert receipt["finished_at_us"] > 0 and receipt["hostname"]
            assert not observe_query_finish(keeper, admin.client, never_sent)
            assert not observe_query_finish(keeper, admin.client, legacy)

            # Reusing the same ID after the first attempt ended is allowed.
            # Its persisted receipt cannot prove that a retry will never run.
            with closing(send(admission.query_id)) as replay:
                assert replay.getresponse().read() == b"1\t0\n"
            await admin.execute("SYSTEM FLUSH LOGS query_log")
            assert not observe_query_finish(keeper, admin.client, marker)
            assert keeper.get(marker)[0] == durable

            fence = _acquire(keeper, root)
            assert all(
                not isinstance(result, Exception)
                for result in _publish(keeper, root, fence, successor)
            )
            assert any(
                isinstance(result, NotEmptyError)
                for result in _mark_retired(keeper, root, generation)
            )
            assert (
                keeper.exists(marker)
                and keeper.exists(never_sent)
                and keeper.exists(legacy)
            )
        finally:
            if intake is not None:
                intake.close()
            if verifier is not None:
                verifier.stop()
                verifier.close()
            if keeper.connected and keeper.exists(root):
                keeper.delete(root, recursive=True)
            keeper.stop()
            keeper.close()
            for name in (generation, successor):
                await admin.execute(f"DROP DATABASE IF EXISTS {name} SYNC")
            await admin.execute(f"DROP USER IF EXISTS {account}")


@pytest.mark.asyncio
@pytest.mark.parametrize("crash_window", ["before_send", "after_send"])
async def test_dispatch_claim_survives_credential_holder_death(
    clickhouse, crash_window
):
    import asyncio
    import json
    import subprocess
    import sys

    from kazoo.client import KazooClient
    from kazoo.exceptions import NoAuthError, NotEmptyError
    from kazoo.security import make_acl, make_digest_acl
    from tigrbl_migrations.publication.clickhouse._completion_evidence import (
        observe_query_finish,
    )

    keeper_host = f"127.0.0.1:{int(os.environ['TIGRBL_TEST_CLICKHOUSE_KEEPER_PORT'])}"
    root = f"/tigrbl_{uuid4().hex}"
    generation, successor = (f"tg_gen_{uuid4().hex}" for _ in range(2))
    account, password = f"tg_reader_{uuid4().hex}", uuid4().hex
    keeper = KazooClient(hosts=keeper_host, timeout=5)
    control_auth = uuid4().hex
    worker_auth = uuid4().hex
    control_acl = make_digest_acl("control", control_auth, all=True)
    worker_acl = make_digest_acl("dispatch", worker_auth, read=True, write=True)
    observe_acl = make_acl("world", "anyone", read=True)
    enroll_acl = make_acl("world", "anyone", read=True, create=True)
    sql = "SELECT toUInt8(id), sleep(2) FROM records WHERE id=1"
    dispatcher_program = """
import json
import os
import sys
from kazoo.client import KazooClient
from tigrbl_migrations.publication.clickhouse._read_dispatch import DispatchRejected, ReadDispatcher

keeper = KazooClient(hosts=sys.argv[1], timeout=5)
keeper.start(timeout=5)
keeper.add_auth("digest", "dispatch:" + os.environ["TIGRBL_DISPATCH_KEEPER_TEST_AUTH"])
root, host, port, generation, account, phase = sys.argv[2:]

class InstrumentedDispatcher(ReadDispatcher):
    def _open_request(self, admission, sql):
        if phase == "before_send":
            print("checkpoint " + admission.marker(root), file=sys.stderr, flush=True)
            sys.stdin.readline()
        http = super()._open_request(admission, sql)
        if phase == "after_send":
            print("checkpoint " + admission.marker(root), file=sys.stderr, flush=True)
            sys.stdin.readline()
        return http

dispatcher = InstrumentedDispatcher(
    keeper, root, host, int(port), generation, account,
    os.environ["TIGRBL_DISPATCH_TEST_PASSWORD"], secure=False,
)
try:
    request = json.loads(sys.stdin.readline())
    try:
        result = dispatcher.dispatch(request["marker"], request["sql"])
    except DispatchRejected:
        print(json.dumps({"rejected": True}), flush=True)
    else:
        print(json.dumps({"rows": result}), flush=True)
finally:
    keeper.stop()
    keeper.close()
"""

    def process(phase):
        # Only the worker subprocess receives the ClickHouse password.
        return subprocess.Popen(
            [
                sys.executable,
                "-u",
                "-c",
                dispatcher_program,
                keeper_host,
                root,
                clickhouse["host"],
                str(clickhouse["port"]),
                generation,
                account,
                phase,
            ],
            env={
                **os.environ,
                "TIGRBL_DISPATCH_TEST_PASSWORD": password,
                "TIGRBL_DISPATCH_KEEPER_TEST_AUTH": worker_auth,
            },
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            encoding="utf-8",
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )

    def request(marker, sql_text):
        return json.dumps({"marker": marker, "sql": sql_text}) + "\n"

    async def wait_checkpoint(worker):
        while line := await asyncio.to_thread(worker.stderr.readline):
            if line.startswith("checkpoint "):
                return line.removeprefix("checkpoint ").strip()
        pytest.fail("Dispatcher exited before reaching its requested crash point")

    def replacement(marker):
        with process("normal") as worker:
            stdout, stderr = worker.communicate(request(marker, sql), timeout=10)
            assert worker.returncode == 0, stderr
            return json.loads(stdout)

    keeper.start(timeout=5)
    async with registry_session(clickhouse) as admin:
        try:
            for name in (generation, successor):
                await _stage(admin, name, "base", 1)
                keeper.ensure_path(f"{root}/generations/{name}")
            keeper.ensure_path(f"{root}/retiring")
            await admin.execute(
                f"CREATE USER {account} IDENTIFIED WITH sha256_password BY '{password}' "
                "SETTINGS readonly=1, log_queries=1, log_queries_probability=1, "
                "cancel_http_readonly_queries_on_client_close=0"
            )
            await admin.execute(f"GRANT SELECT ON {generation}.* TO {account}")
            keeper.create(f"{root}/head", generation.encode())
            keeper.add_auth("digest", f"control:{control_auth}")
            for path in (
                root,
                f"{root}/generations",
                f"{root}/retiring",
                f"{root}/head",
            ):
                keeper.set_acls(path, [control_acl, observe_acl])
            keeper.set_acls(
                f"{root}/generations/{generation}", [control_acl, enroll_acl]
            )

            with process(crash_window) as worker:

                def dispatch(marker, sql_text):
                    worker.stdin.write(request(marker, sql_text))
                    worker.stdin.flush()
                    line = worker.stdout.readline()
                    if not line:
                        raise ConnectionError(
                            "dispatcher died before returning a result"
                        )
                    return json.loads(line)

                mapping = {
                    **clickhouse,
                    "username": account,
                    "password": "",
                    "publication_keeper_hosts": keeper_host,
                    "publication_keeper_path": root,
                    "publication_reader_generation": generation,
                    "publication_read_dispatch": dispatch,
                    "publication_dispatch_marker_acl": [
                        control_acl,
                        worker_acl,
                        observe_acl,
                    ],
                }
                async with registry_session(mapping) as reader:
                    reading = asyncio.create_task(
                        asyncio.to_thread(asyncio.run, reader.execute(sql))
                    )
                    try:
                        marker = await asyncio.wait_for(
                            wait_checkpoint(worker), timeout=10
                        )
                        pending, _ = keeper.get(marker)
                        initial = json.loads(pending)
                        query_id = initial["admission"]["query_id"]
                        assert initial["dispatch_claim"]
                        with pytest.raises(NoAuthError):
                            reader._keeper.set(marker, b"{}")
                        with pytest.raises(NoAuthError):
                            reader._keeper.delete(marker)
                        if crash_window == "after_send":
                            for _ in range(60):
                                active = admin.client.query(
                                    "SELECT count() FROM system.processes "
                                    "WHERE query_id = {query_id:String}",
                                    parameters={"query_id": query_id},
                                ).result_rows
                                if active == [(1,)]:
                                    break
                                await asyncio.sleep(0.025)
                            else:
                                pytest.fail(
                                    "Claimed ClickHouse query never became active"
                                )
                        else:
                            assert await asyncio.to_thread(replacement, marker) == {
                                "rejected": True
                            }
                    finally:
                        worker.kill()
                        with pytest.raises(ConnectionError, match="dispatcher died"):
                            await asyncio.wait_for(reading, timeout=10)

            assert await asyncio.to_thread(replacement, marker) == {"rejected": True}
            if crash_window == "before_send":
                await admin.execute("SYSTEM FLUSH LOGS query_log")
                assert not observe_query_finish(keeper, admin.client, marker)
                assert keeper.get(marker)[0] == pending
            else:
                for _ in range(50):
                    await admin.execute("SYSTEM FLUSH LOGS query_log")
                    if observe_query_finish(keeper, admin.client, marker):
                        break
                    await asyncio.sleep(0.1)
                else:
                    pytest.fail("No bound completion after dispatcher died")
                record = json.loads(keeper.get(marker)[0])
                assert (
                    record["query_finish"]["dispatch_claim"]
                    == initial["dispatch_claim"]
                )
                assert admin.client.query(
                    "SELECT count() FROM system.query_log WHERE type = 'QueryFinish' "
                    "AND query_id = {query_id:String}",
                    parameters={"query_id": query_id},
                ).result_rows == [(1,)]

            def complete(fresh_marker, sql_text):
                with process("normal") as worker:
                    stdout, stderr = worker.communicate(
                        request(fresh_marker, sql_text), timeout=10
                    )
                    assert worker.returncode == 0, stderr
                    return [tuple(row) for row in json.loads(stdout)["rows"]]

            async with registry_session(
                {**mapping, "publication_read_dispatch": complete}
            ) as reader:
                result = await asyncio.to_thread(
                    asyncio.run, reader.execute("SELECT toUInt8(id) FROM records")
                )
                assert result == [(1,)]

            fence = _acquire(keeper, root)
            assert all(
                not isinstance(result, Exception)
                for result in _publish(keeper, root, fence, successor)
            )
            assert any(
                isinstance(result, NotEmptyError)
                for result in _mark_retired(keeper, root, generation)
            )
            assert keeper.exists(marker)
        finally:
            if keeper.connected and keeper.exists(root):
                keeper.delete(root, recursive=True)
            keeper.stop()
            keeper.close()
            for name in (generation, successor):
                await admin.execute(f"DROP DATABASE IF EXISTS {name} SYNC")
            await admin.execute(f"DROP USER IF EXISTS {account}")


def test_generation_reader_wraps_native_session_only_when_configured(monkeypatch):
    import asyncio
    from unittest.mock import MagicMock

    from tigrbl_engine_clickhouse.engine import clickhouse_engine
    from tigrbl_engine_clickhouse.session import ClickHouseSession

    keeper = MagicMock()
    keeper.get.return_value = (b"generation_one", MagicMock(version=3))
    keeper.transaction.return_value.commit.return_value = []
    monkeypatch.setattr("kazoo.client.KazooClient", lambda **kw: keeper)
    _, native = clickhouse_engine()
    assert type(native()) is ClickHouseSession
    keeper.start.assert_not_called()
    engine, factory = clickhouse_engine(
        mapping={
            "publication_keeper_hosts": "localhost:2181",
            "publication_keeper_path": "/catalog",
        }
    )
    reader = factory()
    try:
        assert reader.read_only
        assert isinstance(reader._session, ClickHouseSession)
        assert reader._session._engine.database == "generation_one"
        assert engine.database == "default"
        keeper.transaction.return_value.check.assert_called_once_with(
            "/catalog/head", version=3
        )
    finally:
        asyncio.run(reader.close())
    keeper.close.assert_called_once()
