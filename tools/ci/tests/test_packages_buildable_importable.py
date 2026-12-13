from __future__ import annotations

from pathlib import Path
import importlib
import importlib.util
import sys
from dataclasses import dataclass
from typing import Iterable

import pytest


try:
    import tomllib
except ImportError:  # pragma: no cover
    import tomli as tomllib


REPO_ROOT = Path(__file__).resolve().parents[3]
PKGS_ROOT = REPO_ROOT / "pkgs"


@dataclass(frozen=True)
class PackageRecord:
    name: str
    package_dir: Path
    pyproject_path: Path
    module_name: str | None


def _iter_active_pyprojects() -> Iterable[Path]:
    for path in sorted(PKGS_ROOT.rglob("pyproject.toml")):
        if "archive" in path.parts:
            continue
        if path.parent.name == "__pycache__":
            continue
        if path.parent == PKGS_ROOT:
            continue
        yield path


def _discover_package_modules() -> list[PackageRecord]:
    records: list[PackageRecord] = []
    for pyproject_path in _iter_active_pyprojects():
        data = tomllib.loads(pyproject_path.read_text(encoding="utf-8"))
        project = data.get("project", {})
        name = project.get("name")
        if not isinstance(name, str) or not name:
            continue

        root = pyproject_path.parent
        tool = data.get("tool", {})
        if tool.get("uv", {}).get("package") is False:
            records.append(PackageRecord(name, root, pyproject_path, None))
            continue
        hatch_packages = (
            tool.get("hatch", {}).get("build", {}).get("targets", {})
            .get("wheel", {}).get("packages", ())
        )
        if hatch_packages:
            for entry in hatch_packages:
                package = root / entry
                records.append(PackageRecord(name, package, pyproject_path, package.name))
            continue
        module_name = name.replace("-", "_")
        package = root / "src" / module_name
        if not package.is_dir():
            package = root / module_name
        if not package.is_dir():
            package = root
        records.append(PackageRecord(name, package, pyproject_path, module_name))
    return records


def _clear_unspecced_stub(module_name: str) -> None:
    module = sys.modules.get(module_name)
    if module is None or getattr(module, "__spec__", None) is not None:
        return

    prefix = f"{module_name}."
    for loaded_name in list(sys.modules):
        if loaded_name == module_name or loaded_name.startswith(prefix):
            sys.modules.pop(loaded_name, None)


def test_all_packages_buildable_and_importable(monkeypatch) -> None:
    failures: list[tuple[str, str]] = []
    records = _discover_package_modules()
    assert records, "No package records discovered under pkgs/"
    for record in records:
        for path in record.package_dir.rglob("*.py"):
            try:
                compile(path.read_bytes(), str(path), "exec")
            except (OSError, SyntaxError) as exc:
                failures.append((record.name, f"compile failure: {exc}"))
        if record.module_name is None:
            continue

        source_root = record.package_dir.parent
        if record.package_dir == record.pyproject_path.parent:
            source_root = record.package_dir
        monkeypatch.syspath_prepend(str(source_root))
        _clear_unspecced_stub(record.module_name)
        if importlib.util.find_spec(record.module_name) is None:
            failures.append((record.name, f"module '{record.module_name}' not importable from {source_root}"))
            continue

        try:
            if record.module_name in {
                "tigrbl_codec_jsonrpc", "tigrbl_protocol_jsonrpc", "tigrbl_canon"
            } and record.module_name not in sys.modules:
                with pytest.deprecated_call(match=record.module_name):
                    importlib.import_module(record.module_name)
            else:
                importlib.import_module(record.module_name)
        except Exception as exc:
            failures.append((record.name, f"import failure: {exc}"))

    assert not failures, "Package buildability/importability failures:\n" + "\n".join(
        f"- {name}: {reason}" for name, reason in failures
    )
