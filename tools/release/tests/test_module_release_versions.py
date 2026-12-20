"""Run the same source contract in PR validation and publication."""

from pathlib import Path

import pytest

from tools.release.release_automation import Version, python_projects, ROOT
from tools.release.verify_versions import check_metadata, version_modules


@pytest.mark.unit
@pytest.mark.parametrize("project", python_projects(), ids=lambda p: p["name"])
def test_module_release_versions(project):
    directory = (ROOT / project["path"]).parent
    readme = (directory / "README.md").read_text(encoding="utf-8")
    if "Source version: " in readme:
        assert f'Source version: {project["version"]}"' in readme
    modules = list(version_modules(directory, project["name"]))
    if project["name"] == "tigrbl_model":
        assert modules == ["tigrbl_model"]


@pytest.mark.unit
@pytest.mark.parametrize("layout", ["", "src"])
def test_reject_stale_version(tmp_path: Path, layout):
    module = tmp_path / layout / "tigrbl_model"
    module.mkdir(parents=True)
    (module / "__init__.py").write_text('__version__ = "0.4.6"')
    with pytest.raises(ValueError, match="derive __version__"):
        list(version_modules(tmp_path, "tigrbl_model"))


@pytest.mark.unit
def test_reject_stale_distribution():
    with pytest.raises(ValueError, match="unexpected distribution"):
        check_metadata(
            b"Name: tigrbl-model\nVersion: 0.4.9\n",
            {"name": "tigrbl_model", "version": "0.4.10"},
        )


@pytest.mark.unit
def test_stable_patch():
    assert str(Version.parse("0.4.9").bump("stable-patch")) == "0.4.10"
    with pytest.raises(ValueError, match="finalize"):
        Version.parse("0.4.10.dev1").bump("stable-patch")
