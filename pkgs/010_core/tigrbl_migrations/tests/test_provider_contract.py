"""Exercise migration orchestration with opaque sessions and no database."""

import ast
import re
import sys
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import Mock

import pytest
from tigrbl_migrations import (
    Migration,
    MigrationError,
    MigrationExecutor,
    MigrationLedger,
    StorageComposition,
    StorageManifest,
)


def test_executor_uses_provider_ledger_and_opaque_callback_session():
    session = []
    transaction = object()
    ledger = Mock(spec_set=MigrationLedger)
    ledger.migration_connection = session
    ledger.snapshot.return_value = {"revisions": []}
    ledger.execution.return_value = (ledger.snapshot.return_value, "pending")
    ledger.applied_revisions.return_value = set()
    ledger.pending_executions.return_value = []
    ledger.acquire_lock.side_effect = lambda execution_id: execution_id

    class Provider:
        capabilities = Mock(
            upgrade=True,
            downgrade=True,
            durable_ledger=True,
            execution_lock=True,
            transactional_ddl=True,
            rollback_on_failure=True,
            transaction_mode="native",
        )
        installed = False

        def transaction(self):
            return nullcontext(transaction)

        def ledger(self, connection):
            assert connection is transaction
            return ledger

        def inspect_ledger(self):
            return nullcontext(ledger if self.installed else None)

    provider = Provider()
    manifest = StorageManifest(
        manifest_version="1.0.0",
        component_id="tigrbl.test.storage",
        distribution="test",
        import_root="test",
        schema_contract="1.0.0",
        migration_head="first",
        migrations_package="test.migrations",
    )
    step = Migration(
        "first", manifest.component_id, upgrade=lambda target: target.append("applied")
    )
    executor = MigrationExecutor(
        provider,
        StorageComposition.from_manifests(manifest),
        (step,),
        {manifest.component_id: "1.0.0"},
    )
    assert executor.status()["applied_revisions"] == []
    assert executor.preview().ordered == (step,)
    ledger.bootstrap.assert_not_called()
    execution_id, _ = executor.upgrade(acknowledge_forward_only=True)
    assert session == ["applied"]
    ledger.complete_execution.assert_called_once_with(execution_id, "committed")
    provider.installed = True
    ledger.applied_revisions.return_value = {"first"}
    assert executor.status()["applied_revisions"] == ["first"]
    ledger.execution.return_value = (ledger.snapshot.return_value, "committed")
    assert executor.rollback(execution_id) == "committed"


def test_migration_modules_have_no_driver_imports_or_physical_sql():
    root = Path(__file__).parents[1] / "tigrbl_migrations"
    allowed = (sys.stdlib_module_names - {"sqlite3", "_sqlite3"}) | {
        "packaging",
        "tomli",
        "tigrbl_migrations",
    }
    sql = re.compile(
        r"^\s*(?:CREATE TABLE|DROP TABLE|ALTER TABLE|SELECT .+ FROM|INSERT INTO|UPDATE .+ SET|DELETE FROM)\b",
        re.I | re.S,
    )
    for path in root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    assert alias.name.split(".")[0] in allowed, (path, alias.name)
            elif isinstance(node, ast.ImportFrom) and not node.level:
                assert node.module.split(".")[0] in allowed, (path, node.module)
            elif isinstance(node, ast.Constant) and isinstance(node.value, str):
                assert not sql.match(node.value), (path, node.lineno)


@pytest.mark.parametrize(
    "missing",
    [
        "upgrade",
        "durable_ledger",
        "execution_lock",
        "transactional_ddl",
        "rollback_on_failure",
    ],
)
def test_invalid_guarantees_are_rejected_before_writer_opens(missing):
    provider = Mock()
    caps = provider.capabilities
    caps.transaction_mode = "native"
    caps.upgrade = caps.durable_ledger = caps.execution_lock = True
    caps.rollback_on_failure = caps.transactional_ddl = True
    setattr(caps, missing, False)
    executor = MigrationExecutor(provider, Mock(), (), {})
    with pytest.raises(MigrationError):
        executor.upgrade(acknowledge_forward_only=True)
    provider.transaction.assert_not_called()
