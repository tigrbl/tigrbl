# Pending engine migration boundaries

The package inventory remains at five packages with positive lifecycle proof
and 23 packages awaiting transactional migration providers.

Local pytest verification completed 28 tests. The selection included
`tools/ci/tests/test_engine_migration_inventory.py`,
`tools/ci/tests/test_engine_registration_protocol.py`, and
`pkgs/090_engines/tigrbl_engine_mariadb/tests`.

The registration matrix loaded the package entry points for each pending
package. Every registered kind reported migrations disabled and rejected
provider lookup. The MariaDB test used a disposable MariaDB 11.4 instance
and observed that rolling back a row insert left the table created in the
same transaction visible.

These are capability-boundary tests. Positive conformance requires the
shared lifecycle suite to prove upgrade, downgrade, and recovery against
each engine's actual published data and ledger.
