"""Tigrbl specification schema catalog and bindings."""

from importlib.metadata import PackageNotFoundError as _PackageNotFoundError
from importlib.metadata import version as _distribution_version

from .schema import (
    CURRENT_SCHEMA_VERSION,
    SCHEMA_VERSION,
    SpecSchemaError,
    SpecValidationError,
    UnknownSpecKindError,
    UnsupportedSchemaVersionError,
    identity_fields,
    load_bundle,
    load_manifest,
    load_payload,
    load_schema,
    schema_path,
    schema_versions,
    spec_kinds,
    spec_type,
    validate_payload,
    with_identity,
)

__all__ = [
    "__version__",
    "CURRENT_SCHEMA_VERSION",
    "SCHEMA_VERSION",
    "SpecSchemaError",
    "SpecValidationError",
    "UnknownSpecKindError",
    "UnsupportedSchemaVersionError",
    "identity_fields",
    "load_bundle",
    "load_manifest",
    "load_payload",
    "load_schema",
    "schema_path",
    "schema_versions",
    "spec_kinds",
    "spec_type",
    "validate_payload",
    "with_identity",
]

try:
    __version__ = _distribution_version("tigrbl_spec")
except _PackageNotFoundError:
    # Source-only checkouts do not have installed distribution metadata.
    import tomllib as _tomllib
    from pathlib import Path as _Path

    with (_Path(__file__).resolve().parents[1] / "pyproject.toml").open("rb") as _manifest:
        __version__ = _tomllib.load(_manifest)["project"]["version"]
