"""Real MariaDB feasibility probe for an opt-in versioned catalog.

The disposable schema clone validates a restricted InnoDB subset. This
probe deliberately does not install or advertise a migration provider.
"""

import asyncio
import os
from contextlib import contextmanager
from uuid import uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_engine_mariadb import register
from tigrbl_migrations.publication.mariadb._generation import (
    UnsupportedCatalog,
    clone_generation,
    validate_generation,
)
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
                    clone_generation(staging, previous, candidate)
                    yield staging
                    validate_generation(staging, candidate)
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
                for generation in reversed(probe.generations):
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


def test_generation_reconstructs_foreign_keys_indexes_and_defaults(catalog):
    with catalog.transaction() as staging:
        staging.exec_driver_sql(
            "CREATE TABLE parent (tenant INT, id INT, PRIMARY KEY (tenant, id)) ENGINE=InnoDB"
        )
        staging.exec_driver_sql(
            "CREATE TABLE child (id INT AUTO_INCREMENT PRIMARY KEY, tenant INT NOT NULL, "
            "parent_id INT, label VARCHAR(20) DEFAULT 'fixture', score INT DEFAULT 7, "
            "INDEX ix_label_score (label, score), CONSTRAINT fk_probe "
            "FOREIGN KEY (tenant, parent_id) REFERENCES parent(tenant, id) "
            "ON DELETE CASCADE ON UPDATE RESTRICT) ENGINE=InnoDB"
        )
        staging.exec_driver_sql("INSERT INTO parent VALUES (1, 3)")
        staging.exec_driver_sql("INSERT INTO child (tenant, parent_id) VALUES (1, 3)")
        staging.exec_driver_sql("ALTER TABLE child AUTO_INCREMENT=20")
    original = catalog.session()
    try:
        with catalog.transaction() as staging:
            staging.exec_driver_sql(
                "INSERT INTO child (tenant, parent_id) VALUES (1, 3)"
            )
            assert staging.exec_driver_sql(
                "SELECT id FROM child ORDER BY id"
            ).scalars().all() == [1, 20]
            with pytest.raises(DBAPIError, match="foreign key constraint"):
                staging.exec_driver_sql(
                    "INSERT INTO child (tenant, parent_id) VALUES (9, 3)"
                )
        current = catalog.session()
        try:
            assert _query(original, "SELECT id FROM child") == [(1,)]
            assert _query(
                current, "SELECT id, label, score FROM child ORDER BY id"
            ) == [(1, "fixture", 7), (20, "fixture", 7)]
            schema = _query(current, "SELECT DATABASE()")[0][0]
            refs = _query(
                current,
                "SELECT REFERENCED_TABLE_SCHEMA, REFERENCED_COLUMN_NAME "
                "FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=DATABASE() "
                "AND CONSTRAINT_NAME='fk_probe' ORDER BY ORDINAL_POSITION",
            )
            assert refs == [(schema, "tenant"), (schema, "id")]
            index = _query(
                current,
                "SELECT COLUMN_NAME FROM information_schema.STATISTICS "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME='child' AND INDEX_NAME='ix_label_score' "
                "ORDER BY SEQ_IN_INDEX",
            )
            assert index == [("label",), ("score",)]
        finally:
            asyncio.run(current.close())
    finally:
        asyncio.run(original.close())

    with catalog.transaction() as staging:
        staging.exec_driver_sql("DELETE FROM parent WHERE tenant=1 AND id=3")
        assert staging.exec_driver_sql("SELECT COUNT(*) FROM child").scalar_one() == 0


def test_generation_rejects_cross_generation_fk_before_publication(catalog):
    with catalog.transaction() as staging:
        staging.exec_driver_sql(
            "CREATE TABLE parent (id INT PRIMARY KEY) ENGINE=InnoDB"
        )
    with catalog.admin.connect() as db:
        before = catalog._head(db)
    with pytest.raises(UnsupportedCatalog, match="within the generation"):
        with catalog.transaction() as staging:
            staging.exec_driver_sql(
                f"CREATE TABLE child (id INT PRIMARY KEY, parent_id INT, "
                f"CONSTRAINT fk_external FOREIGN KEY (parent_id) REFERENCES `{before[1]}`.parent(id))"
            )
    with catalog.admin.connect() as db:
        assert catalog._head(db) == before


def test_generation_rejects_unsupported_views_before_publication(catalog):
    with catalog.admin.connect() as db:
        before = catalog._head(db)
    with pytest.raises(UnsupportedCatalog, match="ordinary InnoDB"):
        with catalog.transaction() as staging:
            staging.exec_driver_sql("CREATE VIEW unsupported_view AS SELECT 1 AS value")
    with catalog.admin.connect() as db:
        assert catalog._head(db) == before


def test_generation_rejects_orphaned_rows_before_publication(catalog):
    with catalog.transaction() as staging:
        staging.exec_driver_sql(
            "CREATE TABLE parent (id INT PRIMARY KEY) ENGINE=InnoDB"
        )
        staging.exec_driver_sql(
            "CREATE TABLE child (id INT PRIMARY KEY, parent_id INT, "
            "CONSTRAINT fk_orphans FOREIGN KEY (parent_id) REFERENCES parent(id)) ENGINE=InnoDB"
        )
        staging.exec_driver_sql("INSERT INTO child VALUES (1, NULL)")
    with catalog.admin.connect() as db:
        before = catalog._head(db)
    with pytest.raises(UnsupportedCatalog, match="staged rows violate"):
        with catalog.transaction() as staging:
            staging.exec_driver_sql("SET SESSION foreign_key_checks=0")
            staging.exec_driver_sql("INSERT INTO child VALUES (2, 99)")
            staging.exec_driver_sql("SET SESSION foreign_key_checks=1")
    with catalog.admin.connect() as db:
        assert catalog._head(db) == before
    reader = catalog.session()
    try:
        assert _query(reader, "SELECT id, parent_id FROM child") == [(1, None)]
    finally:
        asyncio.run(reader.close())
