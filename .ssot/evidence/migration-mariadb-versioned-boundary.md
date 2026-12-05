# MariaDB versioned catalog feasibility

On master base 7dc38d9a, the existing MariaDB package tests first passed
against disposable MariaDB 11.4. The native boundary test rolled back an
insert while the table created in the same transaction remained.

The extended package and unsupported inventory selection passed 29 tests.
The probe created plain InnoDB fixture generations. A row lock in a separate
InnoDB authority transaction serialized publishers while native DDL ran on a
private staging connection. A conditional generation update switched a single
pointer. A stale generation could not replace that pointer. The SELECT-only
reader resolved the authority and opened a normal registry-built MariaDB
session against its selected generation. Readers saw schema, application rows,
and the migration ledger together. An already-open reader retained its old
generation through downgrade. The test-only provider passed shared upgrade,
failed upgrade and downgrade, recovery, successful downgrade, and reapply.

The clone used CREATE TABLE LIKE and copied rows. A concrete foreign-key test
showed the clone omitted an existing constraint. The probe rejected the
incomplete generation and the published generation kept its foreign key.
A supported provider would require faithful cloning or enforce a verified
schema whitelist, explicit reader routing, and safe retention and cleanup of
old and abandoned generations. Writable sessions and online capture were not
exercised. Direct MariaDB capability remains unsupported for migrations.
