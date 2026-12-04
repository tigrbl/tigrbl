"""CLI bindings for downstream migration executor factories."""

from __future__ import annotations

import argparse
import importlib
import json
import sys

from .composition import StorageComposition
from .errors import ExecutionError, MigrationError
from .execution import MigrationExecutor


def configure(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--executor", required=True, metavar="MODULE:FACTORY")
    commands = parser.add_subparsers(dest="migration_command", required=True)
    upgrade = commands.add_parser("upgrade")
    upgrade.add_argument("--acknowledge-forward-only", action="store_true")
    upgrade.add_argument("--plan", action="store_true")
    downgrade = commands.add_parser("downgrade")
    downgrade.add_argument("--to", required=True, metavar="MODULE:COMPOSITION")
    downgrade.add_argument("--plan", action="store_true")
    recovery = commands.add_parser("rollback")
    recovery.add_argument("--execution", required=True)
    commands.add_parser("status")


def _load(reference: str):
    module, separator, attribute = reference.partition(":")
    if not separator or not module or not attribute:
        raise MigrationError("expected an import reference in MODULE:ATTRIBUTE form")
    try:
        return getattr(importlib.import_module(module), attribute)
    except (ImportError, AttributeError) as error:
        raise MigrationError(f"cannot load {reference}") from error


def execute(args: argparse.Namespace) -> int:
    try:
        factory = _load(args.executor)
        if not callable(factory):
            raise MigrationError("--executor must reference a callable factory")
        executor = factory()
        if not isinstance(executor, MigrationExecutor):
            raise MigrationError("--executor factory must return a MigrationExecutor")
        if args.migration_command == "rollback":
            result = {"execution_id": args.execution, "outcome": executor.rollback(args.execution)}
        elif args.migration_command == "status":
            result = executor.status()
        else:
            target = None
            if args.migration_command == "downgrade":
                target = _load(args.to)
                if not isinstance(target, StorageComposition):
                    raise MigrationError("--to must reference a historical StorageComposition")
            if args.plan:
                plan = executor.preview(target)
                execution_id = None
            elif target is None:
                execution_id, plan = executor.upgrade(
                    acknowledge_forward_only=args.acknowledge_forward_only
                )
            else:
                execution_id, plan = executor.downgrade(target)
            result = {
                "execution_id": execution_id,
                "revisions": [step.revision for step in plan.ordered],
                "heads": dict(plan.resulting_heads),
            }
    except ExecutionError as error:
        print(str(error), file=sys.stderr)
        return 1
    except MigrationError as error:
        print(str(error), file=sys.stderr)
        return 2
    print(json.dumps(result, sort_keys=True))
    return 0
