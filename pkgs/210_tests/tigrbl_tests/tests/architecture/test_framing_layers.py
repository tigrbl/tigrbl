"""Package-level direction for serialization, framing and protocol providers."""

import ast
from pathlib import Path

import pytest


PKGS = Path(__file__).resolve().parents[4]


@pytest.mark.parametrize(
    "layer,forbidden",
    [
        ("011_codecs", ("tigrbl_framing", "tigrbl_protocol")),
        ("012_record_framing", ("tigrbl_codec", "tigrbl_protocol")),
        ("013_application_framing", ("tigrbl_protocol",)),
        ("014_framing", ("tigrbl_protocol",)),
        ("015_protocols", ()),
        ("016_containers", ("tigrbl_framing", "tigrbl_protocol", "tigrbl_buffering")),
        ("017_buffering", ("tigrbl_framing", "tigrbl_protocol", "tigrbl_containers")),
    ],
)
def test_framing_dependency_direction(layer, forbidden):
    packages = list((PKGS / layer).glob("*/pyproject.toml"))
    assert packages
    for manifest in packages:
        package = manifest.parent
        for path in (package / package.name).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf8"))):
                names = []
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and not node.level:
                    names = [node.module]
                for name in names:
                    assert not name.startswith(
                        (*forbidden, "tigrbl_kernel", "tigrbl_runtime", "tigrbl_atoms")
                    ), (path, name)
                    if layer in ("012_record_framing", "013_application_framing"):
                        assert name.split(".")[0] != "tigrbl_framing", (path, name)


def test_atoms_reexport_the_facade_and_kernel_links_it_directly():
    from tigrbl_atoms.atoms.framing import records
    from tigrbl_framing import RecordPlan, RecordReader

    assert records.RecordPlan is RecordPlan
    assert records.RecordReader is RecordReader
    assert RecordPlan.__module__.startswith("tigrbl_framing.")
    for path in (PKGS / "045_kernel/tigrbl_kernel/tigrbl_kernel").rglob("*.py"):
        assert "atoms.framing.records import RecordPlan" not in path.read_text(
            encoding="utf8"
        )
