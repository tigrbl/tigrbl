"""Install each release wheel in isolation with candidate and PyPI dependencies."""

from __future__ import annotations

import argparse
import email
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import zipfile


def wheel_project(wheel: Path) -> str:
    with zipfile.ZipFile(wheel) as archive:
        metadata_path = next(
            name for name in archive.namelist() if name.endswith(".dist-info/METADATA")
        )
        return email.message_from_bytes(archive.read(metadata_path))["Name"]


def verify_wheel(
    uv: str, wheel: Path, project: str, constraints: Path, env: dict[str, str]
) -> None:
    module = project.replace("-", "_")
    smoke = f"""
from importlib import import_module, metadata
module = import_module({module!r})
expected = metadata.version({project!r})
if hasattr(module, "__version__") and module.__version__ != expected:
    raise ValueError((module.__name__, module.__version__, expected))
"""
    if module == "tigrbl":
        smoke += (
            "from tigrbl import provideTableHandler, create_table_record, "
            "database_from_context, payload_from_context, deriveTableSpec, makeOp"
            "; from tigrbl_concrete._concrete._engine_session import EngineSession"
            "; from tigrbl_base._base import EngineSessionBase"
            "; assert issubclass(EngineSession, EngineSessionBase)"
        )

    print(f"Verifying {wheel.name}", flush=True)
    with tempfile.TemporaryDirectory(prefix="wheel-", dir=constraints.parent) as isolated:
        venv = Path(isolated) / "venv"
        interpreter = venv / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
        command = [uv, "--no-config", "--quiet"]
        subprocess.run(
            [*command, "venv", "--no-project", "--python", sys.executable, str(venv)],
            cwd=isolated, env=env, check=True,
        )
        subprocess.run(
            [*command, "pip", "install", "--python", str(interpreter),
             "--default-index", "https://pypi.org/simple", "--constraints", str(constraints),
             str(wheel)],
            cwd=isolated, env=env, check=True,
        )
        subprocess.run([str(interpreter), "-I", "-c", smoke], cwd=isolated, env=env, check=True)


def verify(directory: Path) -> None:
    wheels = sorted(directory.resolve().glob("*.whl"))
    if not wheels:
        raise ValueError("No release wheels found")
    uv = shutil.which("uv")
    if uv is None:
        raise RuntimeError("uv is required")
    env = dict(os.environ)
    for key in tuple(env):
        if key.startswith(("UV_INDEX", "UV_EXTRA_INDEX", "UV_DEFAULT_INDEX", "UV_FIND_LINKS", "PIP_INDEX", "PIP_EXTRA_INDEX")) or key in {"PYTHONPATH", "VIRTUAL_ENV", "UV_PROJECT_ENVIRONMENT", "UV_CONSTRAINT", "UV_OVERRIDE", "UV_NO_INDEX"}:
            env.pop(key)

    projects = [(wheel, wheel_project(wheel)) for wheel in wheels]
    with tempfile.TemporaryDirectory(prefix="tigrbl-release-closure-") as isolated:
        constraints = Path(isolated) / "candidates.txt"
        # A constraint selects the candidate only when the wheel being tested requires it.
        constraints.write_text(
            "".join(f"{name} @ {wheel.as_uri()}\n" for wheel, name in projects),
            encoding="utf-8",
        )
        for wheel, name in projects:
            verify_wheel(uv, wheel, name, constraints, env)
    print(f"Verified {len(projects)} wheels in isolated environments.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("directory", type=Path)
    args = parser.parse_args()
    verify(args.directory)


if __name__ == "__main__":
    main()
