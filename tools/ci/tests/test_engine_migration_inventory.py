"""Migration capability boundaries for engines still awaiting a provider."""

from dataclasses import asdict
from importlib.metadata import EntryPoint
from pathlib import Path

import pytest

from tigrbl_core._spec import plugins, registry
from tigrbl_core._spec.engine_spec import EngineSpec
from tigrbl_core._spec.migration_capabilities import MigrationCapabilities
from tools.ci.migration_provider_inventory import inventory

try:
    import tomllib
except ImportError:  # pragma: no cover - Python 3.10
    import tomli as tomllib


REPO_ROOT = Path(__file__).resolve().parents[3]
ENGINE_ROOT = REPO_ROOT / "pkgs" / "090_engines"
ENTRY_POINT_GROUP = "tigrbl.engine_plugins"


@pytest.mark.parametrize("package", inventory(REPO_ROOT)["pending_packages"])
def test_pending_engine_registration_refuses_unsupported_migrations(
    package, monkeypatch
):
    package_path = ENGINE_ROOT / package
    with (package_path / "pyproject.toml").open("rb") as manifest:
        entries = tomllib.load(manifest)["project"]["entry-points"][ENTRY_POINT_GROUP]

    monkeypatch.syspath_prepend(str(package_path / "src"))
    monkeypatch.setattr(plugins, "_LOADED", True)
    monkeypatch.setattr(registry, "_ENGINE_REGISTRY", {})
    for name, target in entries.items():
        EntryPoint(name=name, value=target, group=ENTRY_POINT_GROUP).load()()

    assert set(registry.known_engine_kinds()) == set(entries)
    for kind in registry.known_engine_kinds():
        spec = EngineSpec.from_any({"kind": kind})
        assert spec.supports()["migrations"] == asdict(MigrationCapabilities())
        with pytest.raises(ValueError, match=f"engine '{kind}' has no migration provider"):
            spec.migration_provider()
