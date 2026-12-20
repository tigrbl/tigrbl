from __future__ import annotations

import json
import re
from pathlib import Path

import yaml


REPO_ROOT = Path(__file__).resolve().parents[3]


def _workflow(name: str) -> str:
    return (REPO_ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")


def test_gate_d_workflow_invokes_smokes_validator_and_tests_without_bypass() -> None:
    workflow = _workflow("gate-d-reproducibility.yml")

    assert "tools/conformance/clean_room_package_smoke.py" in workflow
    assert "tools/conformance/installed_package_smoke.py" in workflow
    assert "tools/ci/validate_gate_d_reproducibility.py" in workflow
    assert "tools/ci/tests/test_gate_d_reproducibility.py" in workflow
    assert "continue-on-error" not in workflow


def test_post_promotion_handoff_workflow_fails_if_validation_and_repair_fail() -> None:
    workflow = _workflow("post-promotion-handoff.yml")

    assert "tools/ci/validate_post_promotion_handoff.py" in workflow
    assert "tools/ci/fix_post_promotion_handoff.py" in workflow
    assert "tools/ci/tests/test_post_promotion_handoff.py" in workflow
    assert "Fail when handoff validation stays broken" in workflow
    assert "exit 1" in workflow
    assert (
        "steps.validate-post-promotion-handoff.outcome == 'failure' "
        "&& steps.revalidate-post-promotion-handoff.outcome == 'failure'"
    ) in workflow


def test_post_promotion_handoff_workflow_runs_tigrbl_tests_after_successful_validation() -> None:
    workflow = _workflow("post-promotion-handoff.yml")

    assert "pkgs/210_tests/tigrbl_tests/tests" in workflow
    assert "steps.validate-post-promotion-handoff.outcome == 'success'" in workflow
    assert "steps.revalidate-post-promotion-handoff.outcome == 'success'" in workflow


def test_pr_summary_depends_on_every_validation_job() -> None:
    jobs = yaml.safe_load(_workflow("readme-pr.yml"))["jobs"]
    summary = jobs.pop("ci-success")
    assert set(summary["needs"]) == set(jobs)
    assert summary["name"] == "ci-success"
    assert summary["if"] == "always() && github.event.action != 'closed'"
    assert summary["permissions"] == {}


def test_pr_evidence_files_remain_covered_without_conftest() -> None:
    def selections(command: str) -> set[str]:
        if "--noconftest" not in command:
            return set()
        return set(re.findall(r"\S+/test_\w+\.py", command))

    def job(workflow: str, name: str) -> dict:
        return yaml.safe_load(_workflow(workflow + ".yml"))["jobs"][name]

    evidence = job("evidence-lanes", "evidence-lane")
    matrix = evidence["strategy"]["matrix"]["lane"]
    selection = re.search(r"&&\s*'([^']+)'", matrix)
    assert selection
    pr_lanes = json.loads(selection[1])
    assert "clean-room-package" in pr_lanes
    required = set()
    covered = set()
    for step in evidence["steps"]:
        files = selections(step.get("run", ""))
        required.update(files)
        condition = step.get("if", "")
        if "github.event_name != 'pull_request'" in condition:
            continue
        if any(f"matrix.lane == '{lane}'" in condition for lane in pr_lanes):
            covered.update(files)

    certification = job("release-certification-automation", "evidence-lanes")
    for lane in certification["strategy"]["matrix"]["include"]:
        required.update(selections(lane["cmd"]))
    for gate in ("gate-b-surface-closure", "gate-c-conformance-security"):
        for step in job(gate, gate)["steps"]:
            covered.update(selections(step.get("run", "")))
    assert required
    assert not required - covered
