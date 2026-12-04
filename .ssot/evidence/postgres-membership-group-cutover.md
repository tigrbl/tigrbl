# Grouped PostgreSQL cutover rehearsal

The migration conformance selection passed 82 tests using PostgreSQL 16.
A grouped checkpoint test verifies that one incomplete or undrained source
blocks activation for the full group. Verification failure keeps the
generation uncommitted. Successful activation returns repeatable receipts.

The downstream rehearsal ran against the pinned CIAM runtime with the
source-built migration package. It captured ten membership-related tables
and verified the final snapshot before applying the sealed migration. It
checked the persisted revision and receipts, rejected the retired database
login, and reused sessions through a fresh grant-aware application instance.
It did not exercise an exact Priv image or any production database.
