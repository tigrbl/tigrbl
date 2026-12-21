"""Exercise PR routing, aggregate failures and merge cancellation."""

import json
import tomllib
from pathlib import Path

import pytest
import yaml

from tools.ci.pr_scope import package_jobs, select, validate_docs

ROOT = Path(__file__).resolve().parents[3]
WORKFLOWS = ROOT / ".github/workflows"


def test_real_workspace(monkeypatch):
    monkeypatch.chdir(ROOT)
    packages = tomllib.loads(Path("uv.lock").read_text(encoding="utf-8"))["package"]
    validate_docs([Path("README.md")])
    assert select(
        [Path("README.md"), Path("assets/tigrbl_full_logo.png")], packages
    ) == ("docs", [])
    for shared in [
        "uv.lock",
        "pyproject.toml",
        ".github/workflows/readme-pr.yml",
        "deleted.md",
    ]:
        assert select([Path("README.md"), Path(shared)], packages) == ("full", [])
    root_test = Path("tests/planned/test_appspec_engine_inventory_contract.py")
    assert select([root_test], packages) == ("tests", [root_test.as_posix()])
    core = Path("pkgs/010_core/tigrbl_core")
    mode, targets = select([core / "tests/test_adapter_registry_contract.py"], packages)
    assert mode == "packages"
    assert targets == [
        {"package": "tigrbl-core", "path": (core / "pyproject.toml").as_posix()}
    ]
    mode, targets = select([core / "tigrbl_core/canonical_json.py"], packages)
    assert mode == "packages"
    assert {"tigrbl-core", "tigrbl"} <= {item["package"] for item in targets}


def test_invalid_links(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    readme = Path("README.md")
    readme.write_text('<img src="./missing.png">')
    with pytest.raises(ValueError, match="broken relative link"):
        validate_docs([readme])


@pytest.mark.parametrize("mode", ["docs", "packages", "tests", "full"])
def test_summary(monkeypatch, mode):
    jobs = yaml.safe_load((WORKFLOWS / "readme-pr.yml").read_text())["jobs"]
    summary = jobs.pop("ci-success")
    script = summary["steps"][0]["run"]
    required = {"workflow-source", "readme-standards"}
    if mode == "full":
        required = {
            name
            for name in jobs
            if not name.startswith("proposed-") and name != "selected-tests"
        }
    elif mode == "packages":
        required.add("branch-coverage")
    elif mode == "tests":
        required.add("selected-tests")
    results = {
        name: {"result": "success" if name in required else "skipped"} for name in jobs
    }
    outputs = dict.fromkeys(["coverage", "operator", "reproducibility"], "false")
    outputs.update(mode=mode, packages='{"include":[{}]}', tests='["tests/test_it.py"]')
    results["workflow-source"]["outputs"] = outputs

    def run():
        monkeypatch.setenv("RESULTS", json.dumps(results))
        exec(script, {})  # noqa: S102 - exercise the checked-in aggregate job verbatim

    run()
    for name in required:
        for result in ("skipped", "failure", "cancelled"):
            results[name]["result"] = result
            with pytest.raises(SystemExit):
                run()
        results[name]["result"] = "success"
    outputs.pop("mode")
    with pytest.raises(SystemExit):
        run()


@pytest.mark.parametrize(
    "name", ["readme-pr", "trace-lab-public", "comparative-benchmark-verification"]
)
def test_merge_takes_only_own_pr_slot(name):
    workflow = yaml.load(
        (WORKFLOWS / f"{name}.yml").read_text(), Loader=yaml.BaseLoader
    )
    assert "closed" in workflow["on"]["pull_request"]["types"]
    concurrency = workflow["concurrency"]
    assert "github.event.pull_request.merged" in concurrency["group"]
    assert "github.event.pull_request.number" in concurrency["group"]
    assert "github.event_name == 'pull_request'" in concurrency["cancel-in-progress"]
    for job in workflow["jobs"].values():
        if not job.get("needs"):
            assert "github.event.action != 'closed'" in job["if"]


def test_small_package_jobs(tmp_path):
    row = {"package": "example", "path": str(tmp_path / "pyproject.toml")}
    assert package_jobs([row]) == [row]
    (tmp_path / "tests").mkdir()
    assert package_jobs([row]) == [dict(row, python=f"3.{v}") for v in range(11, 16)]
    pair = [row, dict(row, package="other")]
    assert len(package_jobs(pair)) == 10
    large = pair + [dict(row, package="third")]
    assert package_jobs(large) == large
