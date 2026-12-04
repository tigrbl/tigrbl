"""Run the migration conformance suite from a workspace checkout."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

from migration_provider_inventory import inventory


_SUITE = (
    "pkgs/010_core/tigrbl_migrations/tests",
    "pkgs/010_core/tigrbl_core/tests/test_engine_spec.py",
    "pkgs/090_engines/tigrbl_engine_rom/tests/test_rom_engine.py",
    "pkgs/210_tests/tigrbl_tests/tests/unit/test_cli_cmds.py",
    "pkgs/210_tests/tigrbl_tests/tests/unit/test_migration_startup.py",
)


def main() -> int:
    repository = Path(__file__).resolve().parents[2]
    providers = inventory(repository)["reference_providers"]
    workspace_paths = [str(repository)]
    for package_file in sorted(repository.glob("pkgs/*/*/pyproject.toml")):
        package = package_file.parent
        workspace_paths.append(str(package))
        source = package / "src"
        if source.is_dir():
            workspace_paths.append(str(source))
    env = {**os.environ, "PYTHONPATH": os.pathsep.join(workspace_paths)}
    tests = [*_SUITE, *(provider["test_path"] for provider in providers)]
    return subprocess.call(
        [sys.executable, "-m", "pytest", "-q", *tests, *sys.argv[1:]],
        cwd=repository,
        env=env,
    )


if __name__ == "__main__":
    raise SystemExit(main())
