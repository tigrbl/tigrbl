"""Account for every packaged engine in the migration conformance boundary."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


_REFERENCE_PROVIDERS = {
    "tigrbl_engine_duckdb": ("duckdb",),
    "tigrbl_engine_pgsqli_wal": ("postgres_wal", "sqlite_wal"),
    "tigrbl_engine_postgres": ("postgres",),
    "tigrbl_engine_rom": ("rom",),
    "tigrbl_engine_sqlite": ("sqlite",),
}


def inventory(repository: Path) -> dict[str, list]:
    packages = {
        path.parent.name: path.parent
        for path in (repository / "pkgs" / "090_engines").glob("*/pyproject.toml")
        if path.parent.name.startswith("tigrbl_engine_")
    }
    missing_packages = _REFERENCE_PROVIDERS.keys() - packages.keys()
    if not packages or missing_packages:
        raise ValueError(
            f"engine inventory mismatch: absent reference packages {sorted(missing_packages)}"
        )

    references = []
    for package, registrations in sorted(_REFERENCE_PROVIDERS.items()):
        proof = packages[package] / "tests" / "test_migration_provider.py"
        if not proof.is_file():
            raise ValueError(f"registered migration proof is missing: {proof}")
        references.append(
            {
                "package": package,
                "registrations": list(registrations),
                "test_path": proof.relative_to(repository).as_posix(),
            }
        )

    return {
        "reference_providers": references,
        "pending_packages": sorted(packages.keys() - _REFERENCE_PROVIDERS.keys()),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--require-all",
        action="store_true",
        help="fail while any package lacks a reference proof",
    )
    args = parser.parse_args()
    report = inventory(Path(__file__).resolve().parents[2])
    print(json.dumps(report, indent=2))
    return int(args.require_all and bool(report["pending_packages"]))


if __name__ == "__main__":
    raise SystemExit(main())
