# Opt-in MariaDB versioned migration provider

Disposable MariaDB 11.4 passed 43 tests in the MariaDB package, engine inventory,
package layering and session layer selection. The package proof is
`pkgs/090_engines/tigrbl_engine_mariadb/tests/test_migration_provider.py`.

The registry advertises versioned upgrade, downgrade, rollback on failure and
atomic DDL publication only with the synchronous MariaDB reader configuration.
Direct MariaDB and the MySQL alias report unsupported migration capabilities.
MariaDB permanent DDL still implicitly commits. The adapter uses private InnoDB
generations and a separate InnoDB authority transaction to publish schema, records,
migration ledger and ownership together. It validates generation-local foreign
keys and catalog signatures before publication.

The shared executor proof exercises upgrade, downgrade, failed operations,
idempotent recovery and reapply through separate registry-built readers. A real
server-side disconnect after the conditional pointer update rolls back the
uncommitted pointer and releases writer ownership. The next writer recovers and
the old revision fails the fence. Injecting acknowledgment loss after the server
commit leaves the complete generation live and executor recovery reports
`committed`. Unsupported views fail before publication.

The cleanup proof keeps a reader on its old generation across application
commit and pointer changes, skips its pin, retains recent generations and
reclaims within the requested batch limit after close. Loss of the cleanup
acknowledgment after physical deletion is recoverable from the durable deleting
state. The test service was disposable. The configured session factory is the
read boundary, and application sessions are read-only in publication mode.
