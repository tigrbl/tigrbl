# Pandas and DataFrame versioned migration verification

The tranche starts from master at 7dc38d9a. The locked Python 3.12 workspace
completed 99 targeted tests with no failures or skips. Disposable PostgreSQL 16
and MariaDB 11.4 covered the existing service-backed cases. Repository README
standards passed all 57 checks.

The Pandas and DataFrame package tests resolve the configured providers through
EngineSpec, verify capability flags and check committed data through the normal
session factories. They exercise upgrade, downgrade, failure in both directions,
recovery, reapply, and reader isolation during a migration. The shared CLI tests
exercise both registrations, including recovery after the publication serializer
rejects an unsupported BLOB, and verify status and committed snapshot contents.

The catalog mode provides versioned publication. Embedded frames still reject
migration provider lookup, and the catalog mode does not advertise online backfill
or a cutover barrier. The 20 pending packages passed unsupported-registration
checks, and the MariaDB implicit DDL commit remained a negative capability case.
This tranche raises reference lifecycle coverage to 9 of 29 engine packages,
across 10 registrations. The all-engine gate remains open.
