# NumPy versioned migration verification

The NumPy registration uses a dedicated SQLite publication catalog. Its
configured application table is presented through a read-only NumPy session
from an NPZ archive whose schema and ledger commit in the same transaction.
The archive loads with pickling disabled. Direct arrays and filesystem inputs
continue to report transactional migrations as unsupported.

The package test verifies versioned capabilities, upgrade, downgrade, failed
upgrade and downgrade, recovery, reapply, and visibility through the engine's
session factory. The CLI registration case checks the previously committed
archive after rejection of a BLOB, then exercises recovery, upgrade, downgrade,
and reapply.

With Pandas, DataFrame, and NumPy in the tranche, the locked Python 3.12 run
against the provider and boundary suite returned 110 passes and one existing
expected failure. PostgreSQL 16 and MariaDB 11.4 ran in disposable containers.
The README standards suite passed 57 checks. The inventory has 10 positive
packages and 11 registrations, with 19 packages still pending. The remaining
unsupported-capability cases still provide boundary evidence only.
