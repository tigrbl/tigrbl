"""Guarantees of an atomic catalog switch, separate from native DDL."""

from tigrbl_core._spec.migration_capabilities import MigrationCapabilities


def versioned_capabilities() -> MigrationCapabilities:
    return MigrationCapabilities(
        upgrade=True,
        downgrade=True,
        rollback_on_failure=True,
        transactional_ddl=True,
        transaction_mode="versioned",
    )
