"""Check the release contract without importing optional dependencies."""

from pathlib import Path
import tomllib
import pytest

ROOT = Path(__file__).resolve().parents[3]


@pytest.mark.unit
@pytest.mark.parametrize(
    "package,relative",
    [
        ("pkgs/040_atoms/tigrbl_atoms", "tigrbl_atoms/py.typed"),
        ("pkgs/150_client/tigrbl_client", "tigrbl_client/py.typed"),
        ("pkgs/080_facade/tigrbl", "tigrbl/py.typed"),
    ],
)
def test_inline_typing_markers(package, relative):
    directory = ROOT / package
    project = tomllib.loads((directory / "pyproject.toml").read_text(encoding="utf-8"))[
        "project"
    ]
    assert "Typing :: Typed" in project["classifiers"]
    assert (directory / relative).is_file()
