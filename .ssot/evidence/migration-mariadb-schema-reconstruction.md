# MariaDB generation reconstruction boundary

Against disposable MariaDB 11.4, the package and unsupported-registration
selection passed 32 tests. The package-owned reconstruction helper cloned
plain InnoDB tables and their data, restored generation-local foreign keys,
and compared canonical table definitions and foreign-key signatures before
allowing the staged schema to proceed.

The real composite foreign-key counterexample passed. Both foreign-key
columns referred to the new generation, the cascade remained functional, the
secondary index preserved column order, and registry-built readers observed
the defaults and next auto-increment value. The earlier shared executor
lifecycle, recovery, reapply, stale-generation rejection, and pinned-reader
tests also passed with the reconstruction helper.

The staged validator rejected a view, a cross-generation foreign key and an
orphan row inserted while foreign-key checks were disabled. Each rejection
preserved the authoritative pointer. The supported subset excludes other
storage engines, partitions, views, triggers, routines, events, and generated
or invisible columns. The internal helper does not register a migration
provider. A shipped opt-in adapter, orphan-generation reconciliation across
process failures, and bounded retention of pinned generations remain open.
