"""Real MariaDB feasibility probe for an opt-in versioned catalog.

The disposable schema clone only supports plain InnoDB fixture tables. This
probe deliberately does not install or advertise a migration provider.
"""

import asyncio
from contextlib import contextmanager
import os
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError

from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_mariadb import register
from tigrbl_migrations.testing import assert_transactional_migration_lifecycle


class _CatalogProbe:
    def __init__(self, admin, reader_url, authority):
        self.admin = admin
        self.reader_url = reader_url
        self.reader_authority = create_engine(reader_url.set(database=authority))
        self.authority = authority
        self.generations = []
        self.engines = []

    def _new_generation(self):
        name = f"tg_gen_{uuid4().hex}"
        with self.admin.begin() as db:
            db.exec_driver_sql(f"CREATE DATABASE `{name}`")
        self.generations.append(name)
        return name

    def _head(self, db, *, lock=False):
        sql = f"SELECT generation_id, database_name FROM `{self.authority}`.catalog WHERE id=1"
        return db.exec_driver_sql(sql + (" FOR UPDATE" if lock else "")).one()

    def _reader(self, name):
        spec = EngineSpec.from_any(
            {
                "kind": "mariadb",
                "dsn": self.reader_url.set(database=name).render_as_string(
                    hide_password=False
                ),
            }
        )
        assert not spec.supports()["migrations"]["transactional_ddl"]
        with pytest.raises(ValueError, match="no migration provider"):
            spec.migration_provider()
        engine, factory = spec.build()
        self.engines.append(engine)
        return factory()

    def session(self):
        with self.reader_authority.connect() as db:
            _, name = self._head(db)
        return self._reader(name)

    def switch(self, db, revision, name):
        result = db.exec_driver_sql(
            f"UPDATE `{self.authority}`.catalog SET generation_id=generation_id+1, "
            "database_name=%s WHERE id=1 AND generation_id=%s",
            (name, revision),
        )
        return result.rowcount == 1

    @contextmanager
    def transaction(self):
        # Keep InnoDB pointer ownership on a separate connection. Implicit
        # commits on the staging connection cannot publish or release it.
        with self.admin.begin() as authority:
            revision, previous = self._head(authority, lock=True)
            candidate = self._new_generation()
            engine = create_engine(self.admin.url.set(database=candidate))
            try:
                with engine.connect() as staging:
                    tables = (
                        staging.exec_driver_sql(
                            "SELECT TABLE_NAME FROM information_schema.TABLES "
                            "WHERE TABLE_SCHEMA=%s ORDER BY TABLE_NAME",
                            (previous,),
                        )
                        .scalars()
                        .all()
                    )
                    for table in tables:
                        # Fixture names are generated or defined by the shared test.
                        assert table.replace("_", "").isalnum()
                        staging.exec_driver_sql(
                            f"CREATE TABLE `{table}` LIKE `{previous}`.`{table}`"
                        )
                        staging.exec_driver_sql(
                            f"INSERT INTO `{table}` SELECT * FROM `{previous}`.`{table}`"
                        )
                    staging.commit()
                    yield staging
                    staging.commit()
                with self.admin.begin() as grants:
                    grants.exec_driver_sql(
                        f"GRANT SELECT ON `{candidate}`.* TO %s@%s",
                        (self.reader_url.username, "%"),
                    )
                assert self.switch(authority, revision, candidate)
            finally:
                engine.dispose()

    @contextmanager
    def inspect(self):
        with self.admin.connect() as db:
            _, name = self._head(db)
        engine = create_engine(self.admin.url.set(database=name))
        try:
            with engine.connect() as db:
                yield db, db.exec_driver_sql("SHOW TABLES").scalars().all()
        finally:
            engine.dispose()


@pytest.fixture
def catalog():
    dsn = os.environ.get("TIGRBL_MIGRATIONS_TEST_MARIADB_DSN")
    if not dsn or os.environ.get("TIGRBL_TEST_MARIADB_DISPOSABLE") != "1":
        pytest.skip(
            "requires explicit opt-in to disposable MariaDB with schema and user privileges"
        )

    register()
    admin = create_engine(dsn, hide_parameters=True)
    nonce = uuid4().hex
    authority = f"tg_authority_{nonce}"
    reader = f"tg_reader_{nonce}"
    password = uuid4().hex
    url = make_url(dsn).set(username=reader, password=password)
    probe = _CatalogProbe(admin, url, authority)
    try:
        initial = probe._new_generation()
        with admin.begin() as db:
            db.exec_driver_sql(f"CREATE DATABASE `{authority}`")
            db.exec_driver_sql(
                "CREATE USER %s@%s IDENTIFIED BY %s", (reader, "%", password)
            )
            db.exec_driver_sql(f"GRANT SELECT ON `{initial}`.* TO %s@%s", (reader, "%"))
            db.exec_driver_sql(
                f"GRANT SELECT ON `{authority}`.* TO %s@%s", (reader, "%")
            )
            db.exec_driver_sql(
                f"CREATE TABLE `{authority}`.catalog ("
                "id INT PRIMARY KEY, generation_id BIGINT NOT NULL, "
                "database_name VARCHAR(64) NOT NULL) ENGINE=InnoDB"
            )
            db.exec_driver_sql(
                f"INSERT INTO `{authority}`.catalog VALUES (1, 0, %s)", (initial,)
            )
        yield probe
    finally:
        probe.reader_authority.dispose()
        for engine in probe.engines:
            engine.dispose()
        try:
            with admin.begin() as db:
                db.exec_driver_sql("DROP USER IF EXISTS %s@%s", (reader, "%"))
                db.exec_driver_sql(f"DROP DATABASE IF EXISTS `{authority}`")
                for generation in probe.generations:
                    db.exec_driver_sql(f"DROP DATABASE IF EXISTS `{generation}`")
        finally:
            admin.dispose()


def _query(session, sql):
    return asyncio.run(session.execute(text(sql))).all()


def test_generation_lifecycle_visible_through_registry_readers(catalog):
    pinned = []

    def verify(extra):
        session = catalog.session()
        try:
            tables = {row[0] for row in _query(session, "SHOW TABLES")}
            assert ("migration_extra" in tables) is extra
            if extra:
                assert _query(session, "SELECT id FROM migration_extra") == [(1,)]
                revisions = _query(
                    session, "SELECT revision FROM tigrbl_schema_migrations"
                )
                assert {row[0] for row in revisions} == {"base", "head"}
                if not pinned:
                    pinned.append(catalog.session())
            elif pinned:
                assert _query(pinned[0], "SELECT id FROM migration_extra") == [(1,)]
                assert {
                    row[0]
                    for row in _query(
                        pinned[0], "SELECT revision FROM tigrbl_schema_migrations"
                    )
                } == {"base", "head"}
        finally:
            asyncio.run(session.close())

    try:
        assert_transactional_migration_lifecycle(catalog, verify_artifact=verify)
        with pytest.raises(DBAPIError, match="denied"):
            _query(pinned[0], "UPDATE migration_extra SET id=2")
    finally:
        for session in pinned:
            asyncio.run(session.close())


def test_stale_generation_cannot_replace_new_pointer(catalog):
    with catalog.admin.connect() as db:
        stale, original = catalog._head(db)
    with catalog.transaction() as staging:
        staging.exec_driver_sql("CREATE TABLE records (id INT PRIMARY KEY)")
        staging.exec_driver_sql("INSERT INTO records VALUES (7)")
    with catalog.admin.begin() as db:
        current = catalog._head(db)
        assert current[0] == stale + 1
        assert not catalog.switch(db, stale, original)
        assert catalog._head(db) == current
    reader = catalog.session()
    try:
        assert _query(reader, "SELECT id FROM records") == [(7,)]
    finally:
        asyncio.run(reader.close())


def test_table_like_clone_does_not_preserve_foreign_key(catalog):
    with catalog.transaction() as staging:
        staging.exec_driver_sql(
            "CREATE TABLE parent (id INT PRIMARY KEY) ENGINE=InnoDB"
        )
        staging.exec_driver_sql(
            "CREATE TABLE child (id INT PRIMARY KEY, parent_id INT, "
            "CONSTRAINT fk_probe FOREIGN KEY (parent_id) REFERENCES parent(id)) ENGINE=InnoDB"
        )
    original = catalog.session()
    try:
        assert (
            _query(original, "SHOW CREATE TABLE child")[0][1].find("FOREIGN KEY") >= 0
        )
    finally:
        asyncio.run(original.close())
    with pytest.raises(_IncompleteClone), catalog.transaction() as staging:
        definition = staging.exec_driver_sql("SHOW CREATE TABLE child").one()[1]
        assert "FOREIGN KEY" not in definition
        # This deliberately proves a fixture clone limitation without publishing
        # the incomplete generation.
        raise _IncompleteClone
    current = catalog.session()
    try:
        assert "FOREIGN KEY" in _query(current, "SHOW CREATE TABLE child")[0][1]
    finally:
        asyncio.run(current.close())


class _IncompleteClone(Exception):
    pass
