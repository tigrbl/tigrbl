from pathlib import Path

import yaml


def test_registry_upload_waits_for_built_wheel_dependency_verification():
    root = Path(__file__).resolve().parents[2]
    jobs = yaml.safe_load((root / ".github/workflows/publish.yml").read_text())["jobs"]
    assert "verify-python-distribution-closure" in jobs["publish-pypi"]["needs"]
    assert "build-python-packages" in jobs["verify-python-distribution-closure"]["needs"]


def test_master_publish_checks_reviewed_release_before_writing_registries():
    root = Path(__file__).resolve().parents[2]
    source = (root / ".github/workflows/publish.yml").read_text()
    workflow = yaml.safe_load(source)
    jobs = workflow["jobs"]
    prepare = jobs["prepare-release"]
    steps = "\n".join(step.get("run", "") for step in prepare["steps"])

    assert "github.ref == 'refs/heads/master'" in prepare["if"]
    assert "verify-reviewed-plan" in steps
    assert "--require-published" in steps
    assert "validate-release-targets" in steps
    assert "git push" not in source
    assert workflow["permissions"] == {"contents": "read"}
    for target in ("github-release", "publish-pypi"):
        assert "prepare-release" in jobs[target]["needs"]
        assert "needs.prepare-release.result == 'success'" in jobs[target]["if"]
    assert jobs["publish-pypi"]["permissions"]["id-token"] == "write"
