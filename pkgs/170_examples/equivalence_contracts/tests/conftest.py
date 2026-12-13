from __future__ import annotations

from pathlib import Path
import sys

import pytest
from sqlalchemy.engine import Engine


ROOT = Path(__file__).resolve().parents[3]
PROJECT = ROOT / "examples" / "equivalence_contracts"


def _add(path: Path) -> None:
    text = str(path)
    if text not in sys.path:
        sys.path.insert(0, text)


_add(PROJECT / "src")

for base in (ROOT / "pkgs" / "core", ROOT / "pkgs" / "engines", ROOT / "pkgs" / "apps"):
    if not base.is_dir():
        continue
    for child in sorted(base.iterdir()):
        if not child.is_dir():
            continue
        _add(child)
        src = child / "src"
        if src.is_dir():
            _add(src)


@pytest.fixture(scope="session", autouse=True)
def close_equivalence_databases():
    """Keep module-level in-memory databases alive until all scenarios finish."""
    from tigrbl.engine.resolver import reset

    yield
    reset(dispose=True)
    for name, module in tuple(sys.modules.items()):
        if name.startswith("tigrbl_equivalence_contracts.equivalences."):
            engine = getattr(module, "engine", None)
            if isinstance(engine, Engine):
                engine.dispose()
