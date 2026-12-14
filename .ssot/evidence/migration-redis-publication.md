# Standalone Redis versioned migration verification

Baseline master is 7dc38d9a. On the Redis branch, the Python 3.12 migration,
registration, package boundary, and Redis package selections passed 72 tests
using disposable standalone Redis 7. The existing README suite passed 57 tests.

The package suite covers the registered versioned provider, an unconfigured
direct Redis session, shared CLI upgrade and downgrade, recovery and reapply,
read-only snapshot visibility, lease renewal and competing writer rejection,
fenced stale-writer rejection, and ambiguous ack reconciliation. The real
Redis integration uses a disposable instance. The fake Redis variants run in
the ordinary package suite when an external Redis address is unavailable.

One Redis publication stores the authoritative catalog image and generation.
An expired or displaced owner cannot change that image. Redis CacheThrough,
native Redis DDL, online backfill, and cutover remain outside this proof.
The tests do not establish persistence or failover guarantees for a deployed
Redis service. Production publication depends on the Redis service preserving
the reserved catalog keys.

This isolated candidate raises positive coverage against its master base from
seven to eight of 29 packages, across nine registrations. The 21 remaining
packages have no positive proof in this branch. PR #117 remains separate.
