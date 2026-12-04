import importlib.util
from pathlib import Path
import subprocess
import zipfile

import pytest


def write_wheel(directory, name, modules):
    wheel = directory / f"{name}-0.1.0-py3-none-any.whl"
    with zipfile.ZipFile(wheel, "w") as archive:
        prefix = f"{name}-0.1.0.dist-info/"
        archive.writestr(prefix + "METADATA", f"Metadata-Version: 2.1\nName: {name}\nVersion: 0.1.0\n")
        archive.writestr(prefix + "WHEEL", "Wheel-Version: 1.0\nGenerator: closure-test\nRoot-Is-Purelib: true\nTag: py3-none-any\n")
        archive.writestr(prefix + "RECORD", "")
        for module in modules:
            archive.writestr(f"{module}/__init__.py", "")


@pytest.mark.parametrize("has_module", [True, False])
def test_wheel_install_must_supply_its_importable_package(tmp_path, has_module):
    root = Path(__file__).resolve().parents[2]
    spec = importlib.util.spec_from_file_location("closure", root / "tools/release/verify_distribution_closure.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    write_wheel(tmp_path, "closure_probe", ["closure_probe"] if has_module else [])
    write_wheel(tmp_path, "unrelated_probe", ["unrelated_probe", "closure_probe"])

    if has_module:
        module.verify(tmp_path)
    else:
        with pytest.raises(subprocess.CalledProcessError) as exc:
            module.verify(tmp_path)
        assert exc.value.cmd[-2] == "-c"
