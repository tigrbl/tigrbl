"""Check the release contract without importing optional dependencies."""

from pathlib import Path
import tomllib
import ast
import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.unit
@pytest.mark.parametrize(
    "package,relative",
    [
        ("pkgs/090_engines/tigrbl_engine_s3fs", "src/tigrbl_engine_s3fs/__init__.py"),
        (
            "pkgs/090_engines/tigrbl_engine_membloom",
            "src/tigrbl_engine_membloom/__init__.py",
        ),
        (
            "pkgs/090_engines/tigrbl_engine_memdedupe",
            "src/tigrbl_engine_memdedupe/__init__.py",
        ),
        ("pkgs/002_model/tigrbl_model", "tigrbl_model/__init__.py"),
        (
            "pkgs/090_engines/tigrbl_engine_inmemcache",
            "src/tigrbl_engine_inmemcache/__init__.py",
        ),
        (
            "pkgs/090_engines/tigrbl_engine_inmemory",
            "src/tigrbl_engine_inmemory/__init__.py",
        ),
        ("pkgs/090_engines/tigrbl_engine_memkv", "src/tigrbl_engine_memkv/__init__.py"),
        (
            "pkgs/090_engines/tigrbl_engine_memlru",
            "src/tigrbl_engine_memlru/__init__.py",
        ),
        ("pkgs/001_spec/tigrbl_spec", "tigrbl_spec/__init__.py"),
        ("pkgs/090_engines/tigrbl_engine_rom", "src/tigrbl_engine_rom/__init__.py"),
        (
            "pkgs/090_engines/tigrbl_engine_memrate",
            "src/tigrbl_engine_memrate/__init__.py",
        ),
        (
            "pkgs/090_engines/tigrbl_engine_mempubsub",
            "src/tigrbl_engine_mempubsub/__init__.py",
        ),
        (
            "pkgs/090_engines/tigrbl_engine_memqueue",
            "src/tigrbl_engine_memqueue/__init__.py",
        ),
        ("pkgs/090_engines/tigrbl_engine_s3", "src/tigrbl_engine_s3/__init__.py"),
    ],
)
def test_module_release_versions(package, relative):
    directory = ROOT / package
    project = tomllib.loads((directory / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    source = ast.parse((directory / relative).read_bytes())
    values = [
        ast.literal_eval(node.value)
        for node in source.body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "__version__" for t in node.targets)
    ]
    assert values == [project["version"]]
