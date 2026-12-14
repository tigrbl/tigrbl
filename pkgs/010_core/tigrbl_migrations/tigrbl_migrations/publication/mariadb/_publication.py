"""Opt-in MariaDB catalog publication and generation retention."""

from contextlib import ExitStack, contextmanager
from dataclasses import replace
from re import fullmatch
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.pool import NullPool
from tigrbl_core._spec.engine_session_spec import EngineSessionSpec
from tigrbl_core._spec.migration_capabilities import MigrationCapabilities

from tigrbl_migrations.errors import LockError
from tigrbl_migrations.publication.capabilities import versioned_capabilities

from ._generation import _ident, clone_generation, validate_generation

_HEAD = "tigrbl_catalog_head"
_GENERATIONS = "tigrbl_catalog_generations"
_PINS = "tigrbl_catalog_pins"
_PREFIX = "tigrblgen"


def _generation_name(name):
    # The namespace has no GRANT wildcard characters.
    if not fullmatch(_PREFIX + r"[0-9a-f]{32}", name):
        raise ValueError("catalog generation is outside the managed namespace")
    return name


def reader_config(mapping, writer_url):
    config = mapping or {}
    value = config.get("publication_reader_dsn")
    if value is None:
        return None
    reader = make_url(value)
    writer = make_url(writer_url)
    account_host = config.get("publication_reader_host", "%")
    if (
        reader.drivername not in {"mysql+pymysql", "mariadb+pymysql"}
        or writer.drivername not in {"mysql+pymysql", "mariadb+pymysql"}
        or not reader.host
        or any(
            key in reader.query or key in writer.query
            for key in ("init_command", "unix_socket")
        )
        or reader.host != writer.host
        or (reader.port or 3306) != (writer.port or 3306)
        or reader.database != writer.database
        or not reader.database
        or not reader.username
        or reader.username == writer.username
        or not isinstance(account_host, str)
        or not account_host
    ):
        raise ValueError(
            "catalog publication requires a distinct reader on the same MariaDB authority"
        )
    return reader, account_host


class _PinnedSession:
    def __init__(self, underlying, resources):
        super().__init__(underlying, EngineSessionSpec(read_only=True))
        self._catalog_resources = resources

    def apply_spec(self, spec):
        super().apply_spec(replace(spec or EngineSessionSpec(), read_only=True))

    async def _close_impl(self):
        try:
            await super()._close_impl()
        finally:
            self._catalog_resources.close()


class MariaDBPublication:
    """Use separate InnoDB authority locks and private native MariaDB generations."""

    def __init__(self, admin, reader_url, account_host, session_type, raw_session):
        class PinnedSession(_PinnedSession, session_type):
            pass

        self._session = PinnedSession
        self._raw_session = raw_session
        self.admin = admin
        self.reader_url = reader_url
        self.account_host = account_host
        self.reader = create_engine(
            reader_url, isolation_level="READ COMMITTED", hide_parameters=True
        )

    def _initialize(self):
        with self.admin.begin() as db:
            if not db.dialect.is_mariadb or db.dialect.server_version_info < (11, 4):
                raise ValueError("catalog publication requires MariaDB 11.4 or newer")
            found = db.exec_driver_sql(
                "SELECT COUNT(*) FROM information_schema.TABLES "
                "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN (%s,%s,%s) "
                "AND ENGINE='InnoDB'",
                (_HEAD, _GENERATIONS, _PINS),
            ).scalar_one()
            if (
                found == 3
                and db.exec_driver_sql(
                    f"SELECT id FROM {_HEAD} WHERE id=1"
                ).scalar_one_or_none()
                is not None
            ):
                return
            db.exec_driver_sql(
                f"CREATE TABLE IF NOT EXISTS {_HEAD} (id INT PRIMARY KEY, "
                "revision BIGINT NOT NULL, name VARCHAR(64)) ENGINE=InnoDB"
            )
            db.exec_driver_sql(
                f"CREATE TABLE IF NOT EXISTS {_GENERATIONS} (id BIGINT AUTO_INCREMENT PRIMARY KEY, "
                "name VARCHAR(64) NOT NULL UNIQUE, state VARCHAR(12) NOT NULL) ENGINE=InnoDB"
            )
            db.exec_driver_sql(
                f"CREATE TABLE IF NOT EXISTS {_PINS} (name VARCHAR(64) PRIMARY KEY) ENGINE=InnoDB"
            )
            if (
                db.exec_driver_sql(
                    "SELECT COUNT(*) FROM information_schema.TABLES "
                    "WHERE TABLE_SCHEMA=DATABASE() AND TABLE_NAME IN (%s,%s,%s) "
                    "AND ENGINE='InnoDB'",
                    (_HEAD, _GENERATIONS, _PINS),
                ).scalar_one()
                != 3
            ):
                raise ValueError("catalog authority requires InnoDB metadata tables")
            db.exec_driver_sql(
                f"INSERT INTO {_HEAD} VALUES (1, 0, NULL) ON DUPLICATE KEY UPDATE id=id"
            )

    @staticmethod
    def _head(db, lock=False):
        return db.exec_driver_sql(
            f"SELECT revision, name FROM {_HEAD} WHERE id=1"
            + (" FOR UPDATE" if lock else "")
        ).one()

    def _new_generation(self):
        name = _PREFIX + uuid4().hex
        with self.admin.begin() as db:
            db.exec_driver_sql(
                f"INSERT INTO {_GENERATIONS} (name, state) VALUES (%s, 'staging')",
                (name,),
            )
            db.exec_driver_sql(f"INSERT INTO {_PINS} VALUES (%s)", (name,))
        with self.admin.begin() as db:
            db.exec_driver_sql(f"CREATE DATABASE {_ident(name)}")
        return name

    def _publish(self, authority, revision, previous, candidate):
        swapped = authority.exec_driver_sql(
            f"UPDATE {_HEAD} SET revision=revision+1, name=%s WHERE id=1 AND revision=%s",
            (candidate, revision),
        )
        if swapped.rowcount != 1:
            raise LockError("MariaDB catalog writer lost its generation")
        if previous is not None:
            retired = authority.exec_driver_sql(
                f"UPDATE {_GENERATIONS} SET state='retired' WHERE name=%s AND state='current'",
                (previous,),
            )
            if retired.rowcount != 1:
                raise LockError("MariaDB catalog previous generation is inconsistent")
        promoted = authority.exec_driver_sql(
            f"UPDATE {_GENERATIONS} SET state='current' WHERE name=%s AND state='staging'",
            (candidate,),
        )
        if promoted.rowcount != 1:
            raise LockError("MariaDB catalog staging generation is inconsistent")

    def _commit_publication(self, authority, revision, previous, candidate):
        self._publish(authority, revision, previous, candidate)
        authority.commit()

    @contextmanager
    def transaction(self):
        self._initialize()
        with self.admin.begin() as authority:
            revision, previous = self._head(authority, lock=True)
            if previous is not None:
                _generation_name(previous)
            candidate = self._new_generation()
            engine = create_engine(
                self.admin.url.set(database=candidate), poolclass=NullPool
            )
            try:
                with engine.connect() as staging:
                    if previous is not None:
                        clone_generation(staging, previous, candidate)
                    yield staging
                    validate_generation(staging, candidate)
                    staging.commit()
                with self.admin.begin() as db:
                    db.exec_driver_sql(
                        f"GRANT SELECT ON {_ident(candidate)}.* TO %s@%s",
                        (self.reader_url.username, self.account_host),
                    )
                # Verify the actual configured account can read the candidate
                # before switching the authoritative pointer.
                reader = create_engine(
                    self.reader_url.set(database=candidate), poolclass=NullPool
                )
                try:
                    with reader.connect() as db:
                        account = db.exec_driver_sql(
                            "SELECT CURRENT_USER()"
                        ).scalar_one()
                        if account != f"{self.reader_url.username}@{self.account_host}":
                            raise ValueError(
                                "MariaDB catalog reader matched a different account"
                            )
                finally:
                    reader.dispose()
                self._commit_publication(authority, revision, previous, candidate)
            finally:
                engine.dispose()

    @contextmanager
    def _pin(self):
        for _ in range(5):
            with self.reader.connect() as authority:
                _, name = self._head(authority)
                if name is None:
                    yield authority, None
                    return
                _generation_name(name)
                pin = authority.exec_driver_sql(
                    f"SELECT name FROM {_PINS} WHERE name=%s LOCK IN SHARE MODE",
                    (name,),
                ).scalar_one_or_none()
                if pin is None:
                    continue
                state = authority.exec_driver_sql(
                    f"SELECT state FROM {_GENERATIONS} WHERE name=%s", (name,)
                ).scalar_one_or_none()
                if state in {"current", "retired"}:
                    yield authority, name
                    return
        raise LockError("MariaDB committed generation changed while pinning a reader")

    @contextmanager
    def inspect(self):
        self._initialize()
        with self._pin() as (_, name):
            if name is None:
                yield None, ()
                return
            engine = create_engine(
                self.reader_url.set(database=name), poolclass=NullPool
            )
            try:
                with engine.connect() as db:
                    yield db, db.exec_driver_sql("SHOW TABLES").scalars().all()
            finally:
                engine.dispose()

    def session(self):
        with ExitStack() as resources:
            _, name = resources.enter_context(self._pin())
            if name is None:
                raise ValueError("MariaDB has no published catalog generation")
            engine = create_engine(
                self.reader_url.set(database=name), poolclass=NullPool
            )
            resources.callback(engine.dispose)
            underlying = self._raw_session(
                bind=engine, expire_on_commit=False, close_resets_only=False
            )
            return self._session(underlying, resources.pop_all())

    def collect(self, *, limit=8, retain=1):
        """Remove up to limit obsolete generations while retaining recent and pinned ones."""
        if (
            type(limit) is not int
            or not 1 <= limit <= 32
            or type(retain) is not int
            or not 0 <= retain <= 32
        ):
            raise ValueError("invalid generation cleanup limits")
        self._initialize()
        removed = []
        with self.admin.begin() as authority:
            _, current = self._head(authority, lock=True)
            recent = (
                authority.exec_driver_sql(
                    f"SELECT name FROM {_GENERATIONS} WHERE state='retired' ORDER BY id DESC LIMIT %s",
                    (retain,),
                )
                .scalars()
                .all()
            )
            candidates = (
                authority.exec_driver_sql(
                    f"SELECT name FROM {_GENERATIONS} WHERE state IN ('retired','staging','deleting') "
                    "ORDER BY id LIMIT %s",
                    (limit + retain + 32,),
                )
                .scalars()
                .all()
            )
            for name in candidates:
                if len(removed) == limit:
                    break
                if name == current or name in recent:
                    continue
                _generation_name(name)
                try:
                    authority.exec_driver_sql(
                        f"SELECT name FROM {_PINS} WHERE name=%s FOR UPDATE NOWAIT",
                        (name,),
                    ).one()
                except DBAPIError as error:
                    if error.orig.args[0] == 1205:
                        continue
                    raise
                with self.admin.begin() as db:
                    db.exec_driver_sql(
                        f"UPDATE {_GENERATIONS} SET state='deleting' WHERE name=%s",
                        (name,),
                    )
                self._drop_generation(name)
                authority.exec_driver_sql(f"DELETE FROM {_PINS} WHERE name=%s", (name,))
                authority.exec_driver_sql(
                    f"DELETE FROM {_GENERATIONS} WHERE name=%s", (name,)
                )
                removed.append(name)
        return tuple(removed)

    def _drop_generation(self, name):
        with self.admin.begin() as db:
            try:
                db.exec_driver_sql(
                    f"REVOKE SELECT ON {_ident(name)}.* FROM %s@%s",
                    (self.reader_url.username, self.account_host),
                )
            except DBAPIError as error:
                if (
                    error.orig.args[0] != 1141
                ):  # No grant was ever made, or already revoked.
                    raise
            db.exec_driver_sql(f"DROP DATABASE IF EXISTS {_ident(name)}")


class MariaDBProvider:
    """Bind versioned migration and reader factories to a native MariaDB adapter."""

    def __init__(self, writer_url, session_type, raw_session):
        self.writer_url = writer_url
        self.sessions = session_type, raw_session

    def _configured(self, spec):
        return (
            spec.kind == "mariadb"
            and not spec.async_
            and (spec.mapping or {}).get("publication_reader_dsn") is not None
        )

    def migration_capabilities(self, *, spec):
        if not self._configured(spec):
            return MigrationCapabilities()
        reader_config(spec.mapping, self.writer_url(spec.mapping, spec.dsn))
        return versioned_capabilities()

    def migration_provider(self, *, spec):
        if not self._configured(spec):
            raise ValueError(f"engine {spec.kind!r} has no migration provider")
        return self._open(spec.mapping, spec.dsn)

    def _open(self, mapping, dsn):
        url = self.writer_url(mapping, dsn)
        config = reader_config(mapping, url)
        admin = create_engine(
            url,
            isolation_level="READ COMMITTED",
            pool_pre_ping=True,
            pool_size=int(mapping.get("pool_size") or 10),
            max_overflow=int(mapping.get("max_overflow") or 20),
            hide_parameters=True,
        )
        return MariaDBPublication(admin, *config, *self.sessions)

    def build_reader(self, mapping, spec, dsn):
        if spec is not None and (spec.kind != "mariadb" or spec.async_):
            raise ValueError(
                "catalog publication requires the synchronous mariadb engine"
            )
        publication = self._open(mapping, dsn)
        return publication.reader, publication.session
