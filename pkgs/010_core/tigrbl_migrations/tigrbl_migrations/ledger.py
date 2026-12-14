"""Logical migration records owned by a provider transaction."""

from __future__ import annotations

from typing import Any, Iterable, Protocol

from .manifests import StorageManifest
from .migration import Migration


class MigrationLedger(Protocol):
    """Bind revision, execution, ownership and lock operations to one session.

    Snapshots must compare by value across transactions. The provider owns
    encoding, persistence and atomicity with the changes made by callbacks.
    """

    @property
    def migration_connection(self) -> Any: ...

    def begin_execution(
        self, execution_id: str, direction: str, initial_state: dict
    ) -> None: ...

    def execution(self, execution_id: str) -> tuple[dict, str] | None: ...

    def pending_executions(self) -> list[tuple[str, str]]: ...

    def complete_execution(self, execution_id: str, outcome: str) -> None: ...

    def bootstrap(self) -> None: ...

    def applied_revisions(self, *, bootstrap: bool = True) -> set[str]: ...

    def recorded_checksum(self, *, component: str, revision: str) -> str | None: ...

    def record_migration(
        self,
        migration: Migration,
        *,
        artifact_version: str,
        execution_id: str,
        application_mode: str = "executed",
    ) -> None: ...

    def record_component(
        self, manifest: StorageManifest, *, artifact_version: str
    ) -> None: ...

    def claim_objects(
        self,
        manifest: StorageManifest,
        *,
        revision: str,
        state: str = "active",
    ) -> None: ...

    def transfer_objects(
        self,
        object_ids: Iterable[str],
        *,
        source: str,
        destination: str,
        revision: str,
    ) -> None: ...

    def snapshot(self) -> dict[str, list[list[Any]]]: ...

    def revert_revision(self, migration: Migration) -> None: ...

    def reconcile_objects(self, manifest: StorageManifest) -> None: ...

    def acquire_lock(self, execution_id: str | None = None) -> str: ...

    def release_lock(self, execution_id: str) -> None: ...
