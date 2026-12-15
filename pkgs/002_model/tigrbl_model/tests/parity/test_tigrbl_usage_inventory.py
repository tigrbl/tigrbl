"""Track certified parity and remaining direct Pydantic dependencies."""

from __future__ import annotations

import ast
from pathlib import Path


CERTIFIED_IMPORTS = {
    "AliasChoices",
    "BaseModel",
    "ConfigDict",
    "Field",
    "RootModel",
    "ValidationError",
    "create_model",
    "model_validator",
}

CERTIFIED_PYDANTIC_CORE_IMPORTS = {"PydanticUndefined"}

LTAP_CONTRACTS = "060_ops/tigrbl_ops_ltap/tigrbl_ops_ltap/contracts.py"
LTAP_RESOURCES = "070_concrete/tigrbl_concrete/tigrbl_concrete/_concrete/_ltap.py"
ICEBERG_PROVIDER = "090_engines/tigrbl_engine_iceberg/src/tigrbl_engine_iceberg/provider.py"

# These runtime dependencies remain on Pydantic and outside the parity matrix.
DIRECT_PYDANTIC_IMPORTS = {
    LTAP_CONTRACTS: {"JsonValue"},
    "010_core/tigrbl_core/tigrbl_core/schema/materialize.py": {"AfterValidator", "TypeAdapter"},
    "010_core/tigrbl_core/tigrbl_core/schema/result.py": {"TypeAdapter"},
    "010_core/tigrbl_trace/tigrbl_trace/wire.py": {"AwareDatetime", "field_validator"},
}

DIRECT_PYDANTIC_CORE_IMPORTS = {
    ICEBERG_PROVIDER: {"to_jsonable_python"},
}

DIRECT_PYDANTIC_METHOD_OPTIONS = {
    LTAP_RESOURCES: {"model_dump": {"exclude_unset", "mode"}},
}

DIRECT_PYDANTIC_FIELD_OPTIONS = {
    LTAP_CONTRACTS: {"le", "max_length", "min_length"},
    "010_core/tigrbl_trace/tigrbl_trace/wire.py": {
        "gt", "lt", "max_length", "min_length", "pattern", "strict",
    },
}

CERTIFIED_CONFIG_OPTIONS = {
    "extra",
    "from_attributes",
    "json_schema_extra",
}

CERTIFIED_METHOD_OPTIONS = {
    "model_dump": {"by_alias", "exclude_none"},
    "model_dump_json": {"exclude", "exclude_none"},
    "model_validate": set(),
    "model_validate_json": set(),
    "model_json_schema": {"ref_template"},
    "model_rebuild": {"force"},
}

CERTIFIED_FIELD_OPTIONS = {
    "default",
    "default_factory",
    "description",
    "examples",
    "ge",
    "json_schema_extra",
}


def _repo_root() -> Path:
    for parent in Path(__file__).resolve().parents:
        if (parent / "pkgs" / "010_core").is_dir():
            return parent
    raise RuntimeError("Tigrbl repository root not found")


def _runtime_python_files():
    root = _repo_root() / "pkgs"
    included = {
        "000_typing",
        "010_core",
        "020_base",
        "030_orm",
        "040_atoms",
        "045_kernel",
        "050_runtime",
        "060_ops",
        "070_concrete",
        "080_facade",
        "090_engines",
        "150_client",
    }
    for package_layer in included:
        for path in (root / package_layer).rglob("*.py"):
            if "examples" not in path.parts and "tests" not in path.parts:
                yield path


def test_live_runtime_imports_are_certified_or_tracked() -> None:
    direct_imports: dict[str, set[str]] = {}
    root = _repo_root() / "pkgs"
    for path in _runtime_python_files():
        imported: set[str] = set()
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module == "pydantic"
            ):
                imported.update(item.name for item in node.names)

        uncovered = imported - CERTIFIED_IMPORTS
        if uncovered:
            direct_imports[path.relative_to(root).as_posix()] = uncovered

    assert direct_imports == DIRECT_PYDANTIC_IMPORTS


def test_certified_pydantic_core_symbols_cover_live_runtime_imports() -> None:
    certified: set[str] = set()
    direct: dict[str, set[str]] = {}
    root = _repo_root() / "pkgs"
    for path in _runtime_python_files():
        imported: set[str] = set()
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module == "pydantic_core"
            ):
                imported.update(item.name for item in node.names)

        uncovered = imported - CERTIFIED_PYDANTIC_CORE_IMPORTS
        if uncovered:
            direct[path.relative_to(root).as_posix()] = uncovered
        certified.update(imported & CERTIFIED_PYDANTIC_CORE_IMPORTS)
    assert direct == DIRECT_PYDANTIC_CORE_IMPORTS
    assert certified


def test_certified_config_options_cover_direct_runtime_declarations() -> None:
    observed: set[str] = set()
    for path in _runtime_python_files():
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if (
                isinstance(node, ast.Call)
                and isinstance(node.func, ast.Name)
                and node.func.id == "ConfigDict"
            ):
                observed.update(item.arg for item in node.keywords if item.arg)

    assert observed <= CERTIFIED_CONFIG_OPTIONS
    assert observed


def test_certified_method_options_cover_live_runtime_calls() -> None:
    root = _repo_root() / "pkgs"
    direct: dict[str, dict[str, set[str]]] = {}
    for path in _runtime_python_files():
        observed = {name: set() for name in CERTIFIED_METHOD_OPTIONS}
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if not isinstance(node, ast.Call) or not isinstance(node.func, ast.Attribute):
                continue
            name = node.func.attr
            if name in observed:
                observed[name].update(item.arg for item in node.keywords if item.arg)

        uncovered = {
            name: options - CERTIFIED_METHOD_OPTIONS[name]
            for name, options in observed.items()
            if options - CERTIFIED_METHOD_OPTIONS[name]
        }
        if uncovered:
            direct[path.relative_to(root).as_posix()] = uncovered
    assert direct == DIRECT_PYDANTIC_METHOD_OPTIONS


def test_certified_field_options_cover_direct_runtime_declarations() -> None:
    uncovered: dict[str, set[str]] = {}
    root = _repo_root() / "pkgs"
    for path in _runtime_python_files():
        observed: set[str] = set()
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "Field":
                observed.update(item.arg for item in node.keywords if item.arg)
        remaining = observed - CERTIFIED_FIELD_OPTIONS
        if remaining:
            uncovered[path.relative_to(root).as_posix()] = remaining

    assert uncovered == DIRECT_PYDANTIC_FIELD_OPTIONS


def test_tigrbl_model_runtime_source_has_no_pydantic_imports() -> None:
    package_root = Path(__file__).resolve().parents[2] / "tigrbl_model"
    violations = []
    for path in package_root.rglob("*.py"):
        tree = ast.parse(path.read_text(encoding="utf-8-sig"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import) and any(
                item.name == "pydantic" or item.name.startswith("pydantic.")
                for item in node.names
            ):
                violations.append(path)
            if (
                isinstance(node, ast.ImportFrom)
                and node.level == 0
                and node.module
                and (node.module == "pydantic" or node.module.startswith("pydantic."))
            ):
                violations.append(path)
    assert not violations
