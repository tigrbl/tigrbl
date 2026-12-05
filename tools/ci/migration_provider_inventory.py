"""Account for every packaged engine in the migration conformance boundary."""

from __future__ import annotations

import argparse
import json
from pathlib import Path


_REFERENCE_PROVIDERS = {
    "tigrbl_engine_csv": ("csv",),
    "tigrbl_engine_duckdb": ("duckdb",),
    "tigrbl_engine_pgsqli_wal": ("postgres_wal", "sqlite_wal"),
    "tigrbl_engine_postgres": ("postgres",),
    "tigrbl_engine_rom": ("rom",),
    "tigrbl_engine_s3": ("s3",),
    "tigrbl_engine_s3fs": ("s3fs",),
    "tigrbl_engine_sqlite": ("sqlite",),
    "tigrbl_engine_xlsx": ("xlsx",),
}

_SHARED_PROOFS = {
    "tigrbl_engine_s3": "tools/ci/tests/test_object_migration_publication_probe.py",
    "tigrbl_engine_s3fs": "tools/ci/tests/test_object_migration_publication_probe.py",
}

_PENDING_PROVIDER_STRATEGIES = {
    "tigrbl_engine_bigquery": "versioned warehouse publication",
    "tigrbl_engine_clickhouse": "versioned warehouse publication",
    "tigrbl_engine_dataframe": "transactional catalog publication",
    "tigrbl_engine_iceberg": "versioned snapshot catalog publication",
    "tigrbl_engine_inmemcache": "process-local state",
    "tigrbl_engine_inmemory": "process-local state",
    "tigrbl_engine_mariadb": "versioned schema publication",
    "tigrbl_engine_membloom": "process-local state",
    "tigrbl_engine_memdedupe": "process-local state",
    "tigrbl_engine_memkv": "process-local state",
    "tigrbl_engine_memlru": "process-local state",
    "tigrbl_engine_mempubsub": "process-local state",
    "tigrbl_engine_memqueue": "process-local state",
    "tigrbl_engine_memrate": "process-local state",
    "tigrbl_engine_numpy": "transactional catalog publication",
    "tigrbl_engine_pandas": "transactional catalog publication",
    "tigrbl_engine_pyspark": "transactional catalog publication",
    "tigrbl_engine_redis": "atomic namespace and ledger publication",
    "tigrbl_engine_rediscachethrough": "coordinated authoritative-store publication",
    "tigrbl_engine_snowflake": "versioned warehouse publication",
}


def inventory(repository: Path) -> dict[str, list | dict[str, str]]:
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
        shared_proof = _SHARED_PROOFS.get(package)
        proof = (
            repository / shared_proof
            if shared_proof
            else packages[package] / "tests" / "test_migration_provider.py"
        )
        if not proof.is_file():
            raise ValueError(f"registered migration proof is missing: {proof}")
        references.append(
            {
                "package": package,
                "registrations": list(registrations),
                "test_path": proof.relative_to(repository).as_posix(),
            }
        )

    pending = packages.keys() - _REFERENCE_PROVIDERS.keys()
    if pending != _PENDING_PROVIDER_STRATEGIES.keys():
        raise ValueError(
            "migration strategies must account for exactly the pending packages: "
            f"{sorted(pending ^ _PENDING_PROVIDER_STRATEGIES.keys())}"
        )
    return {
        "reference_providers": references,
        "pending_packages": sorted(pending),
        "pending_strategies": dict(sorted(_PENDING_PROVIDER_STRATEGIES.items())),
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
