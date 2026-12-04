# PostgreSQL automatic backfill capture

The migration conformance suite passed 81 tests with PostgreSQL 16 and the
psycopg2 driver. The additional PostgreSQL test uses independent migration and
writer connections with a disposable schema.

It verifies atomic capture of committed inserts, updates, deletes and primary
key changes, rollback of an aborted source write, and exclusion of unselected
columns. A fresh backfill instance resumes the checkpoint, replays tombstones
and preserves a later revocation. An observer checks that a legacy session is
blocked on the activation transaction. When that transaction commits, the
legacy write fails and the activated target retains the revocation.

This evidence applies to the PostgreSQL provider and a single captured source
table. It does not establish the CIAM projection or downstream image
compatibility.
