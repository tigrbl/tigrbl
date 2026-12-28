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


def test_handoff_suite_requires_successful_validation() -> None:
    workflow = _workflow("post-promotion-handoff.yml")

    assert "pkgs/210_tests/tigrbl_tests/tests" in workflow
    assert "steps.validate-post-promotion-handoff.outcome == 'success'" in workflow
    assert "steps.revalidate-post-promotion-handoff.outcome == 'success'" in workflow


def test_master_push_runs_standard_suite_only_in_branch_coverage() -> None:
    def suite_step(workflow: str) -> dict:
        jobs = yaml.safe_load(_workflow(workflow))["jobs"]
        (step,) = (
            step
            for job in jobs.values()
            for step in job["steps"]
            if "pytest -q pkgs/210_tests/tigrbl_tests/tests " in step.get("run", "")
        )
        return step

    master = "github.event_name == 'push' && github.ref == 'refs/heads/master'"
    for workflow in ("gate-e-promotion.yml", "post-promotion-handoff.yml"):
        condition = suite_step(workflow)["if"]
        assert "github.event_name != 'pull_request'" in condition
        assert f"!({master})" in condition

    policy = suite_step("policy-governance.yml")
    assert f"!({master}) &&" in policy["if"]
    assert "PYTEST_ADDOPTS" not in policy.get("env", {})

    trusted = yaml.safe_load(_workflow("trusted-python.yml"))["jobs"]["branch-coverage"]
    assert trusted["uses"] == "./.github/workflows/branch-coverage.yml"
    assert "github.event_name == 'push'" in trusted["if"]
    assert "pytest_filter" not in trusted.get("with", {})
    coverage = yaml.safe_load(_workflow("branch-coverage.yml"))["jobs"][
        "branch-coverage"
    ]
    assert coverage["strategy"]["matrix"]["python-version"] == [
        "3.11",
        "3.12",
        "3.13",
        "3.14",
        "3.15",
    ]
    assert (
        coverage["env"]["PYTEST_FILTER"] == "${{ inputs.pytest_filter || 'not perf' }}"
    )
    assert any(
        '-k "$PYTEST_FILTER"' in step.get("run", "") and "--cov-branch" in step["run"]
        for step in coverage["steps"]
    )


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


def test_only_master_pushes_reduce_cli_and_evidence_matrices() -> None:
    master = "github.event_name == 'push' && github.ref == 'refs/heads/master'"
    trusted = yaml.safe_load(_workflow("trusted-python.yml"))["jobs"]
    for name in (
        "cli-smoke",
        "evidence-lanes",
        "gate-b-surface-closure",
        "gate-c-conformance-security",
        "gate-d-reproducibility",
    ):
        assert trusted[name]["uses"] == f"./.github/workflows/{name}.yml"
        assert "github.event_name == 'push'" in trusted[name]["if"]

    cli = yaml.safe_load(_workflow("cli-smoke.yml"))["jobs"]["cli-smoke"]
    evidence = yaml.safe_load(_workflow("evidence-lanes.yml"))["jobs"]["evidence-lane"]
    versions = " ".join(cli["strategy"]["matrix"]["python-version"].split())
    lanes = " ".join(evidence["strategy"]["matrix"]["lane"].split())
    array = re.compile(r"'(\[.*?\])'")
    assert array.sub("matrix", versions) == (
        "${{ fromJSON(" + master + " && matrix || matrix) }}"
    )
    assert array.sub("matrix", lanes) == (
        "${{ fromJSON(github.event_name == 'pull_request' && matrix || "
        + master
        + " && matrix || matrix) }}"
    )
    minimal, full = map(json.loads, array.findall(versions))
    assert minimal == ["3.11"]
    assert full == ["3.11", "3.12", "3.13", "3.14", "3.15"]
    for gate in ("gate-b-surface-closure", "gate-c-conformance-security"):
        job = yaml.safe_load(_workflow(gate + ".yml"))["jobs"][gate]
        assert (
            json.loads(array.findall(job["strategy"]["matrix"]["python-version"])[-1])
            == full
        )

    pr, push, default = map(json.loads, array.findall(lanes))
    assert pr == ["unit", "clean-room-package", "next-target-datatypes"]
    assert push == ["next-target-datatypes"]
    assert len(default) == 10
    assert set(default) == {
        match[1]
        for step in evidence["steps"]
        if (match := re.search(r"matrix\.lane == '([^']+)'", step.get("if", "")))
    }
    release = next(
        s for s in cli["steps"] if "test_module_release_versions.py" in s.get("run", "")
    )
    assert release["if"] == "matrix.python-version == '3.11'"
    assert any(s.get("with", {}).get("typing") == "false" for s in cli["steps"])


def test_master_evidence_index_jobs_cover_removed_lane_commands() -> None:
    index = (
        REPO_ROOT / "docs/conformance/dev/0.3.18.dev1/EVIDENCE_INDEX.md"
    ).read_text(encoding="utf-8")
    evidence = yaml.safe_load(_workflow("evidence-lanes.yml"))["jobs"]["evidence-lane"]
    removed = set()
    for step in evidence["steps"]:
        condition = step.get("if", "")
        match = re.search(r"matrix\.lane == '([^']+)'", condition)
        if not match or "github.event_name == 'pull_request'" in condition:
            continue
        lane = match[1]
        if lane == "next-target-datatypes":
            continue
        removed.add(lane)
        row = next(
            line for line in index.splitlines() if f"/gate-results/{lane}.md" in line
        )
        refs = re.findall(r"\.github/workflows/([\w-]+\.yml)#([\w-]+)", row)
        assert refs, lane
        covered = set()
        for workflow, job in refs:
            assert workflow != "evidence-lanes.yml"
            owner = yaml.safe_load(_workflow(workflow))["jobs"][job]
            for action in owner["steps"]:
                command = action.get("run", "")
                if "--noconftest" in command or job in {
                    "validate-policy",
                    "gate-d-reproducibility",
                }:
                    covered.update(command.split())
        required = {path for path in step["run"].split() if path.endswith(".py")}
        assert required and required <= covered, (lane, required - covered)
    assert len(removed) == 9


def test_master_pushes_have_one_trigger_per_workflow() -> None:
    workflows = {
        path.stem: yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        for path in (REPO_ROOT / ".github/workflows").glob("*.y*ml")
    }
    pushes = {
        name: workflow["on"]["push"]["branches"]
        for name, workflow in workflows.items()
        if "push" in workflow["on"]
    }
    assert set(pushes) == {
        "trusted-python",
        "gate-runtime-boundary",
        "gate-e-promotion",
        "policy-governance",
        "post-promotion-handoff",
        "readme-standards",
    }
    assert all(branches == ["master"] for branches in pushes.values())

    trusted = workflows["trusted-python"]
    suites = trusted["on"]["workflow_dispatch"]["inputs"]["suite"]["options"]
    assert set(suites) == set(trusted["jobs"])
    for suite in suites:
        assert trusted["jobs"][suite]["uses"] == f"./.github/workflows/{suite}.yml"
        assert set(workflows[suite]["on"]) == {"workflow_call", "workflow_dispatch"}

    certification = workflows["release-certification-automation"]["on"]
    assert set(certification) == {"workflow_call", "workflow_dispatch", "release"}
    assert certification["release"]["types"] == ["published"]


def test_pypi_publisher_uses_a_full_commit_sha() -> None:
    publisher = yaml.safe_load(_workflow("publish.yml"))
    prefix = "cobycloud/actions/actions/pypi-publish@"
    (action,) = (
        step["uses"]
        for job in publisher["jobs"].values()
        for step in job.get("steps", [])
        if step.get("uses", "").startswith(prefix)
    )
    assert re.fullmatch(r"[0-9a-f]{40}", action.removeprefix(prefix))


def test_pull_request_validation_uses_hosted_runners() -> None:
    jobs = yaml.safe_load(_workflow("readme-pr.yml"))["jobs"]
    for name, job in jobs.items():
        if "runs-on" in job:
            assert job["runs-on"] in {"ubuntu-24.04", "ubuntu-latest"}, name
        elif name in {"branch-coverage", "proposed-branch-coverage"}:
            assert job["with"]["hosted_only"] is True, name
        elif name == "runner-policy":
            assert job["with"] == {"policy_only": True}
        else:
            assert job["with"]["use_sad_lewin"] is False, name


def test_actions_and_reusable_workflows_have_immutable_external_refs() -> None:
    # These reusable validators are sourced from the protected default branch.
    trusted = {
        name: f"tigrbl/tigrbl/.github/workflows/{name}.yml@master"
        for name in (
            "branch-coverage",
            "cli-smoke",
            "evidence-lanes",
            "gate-b-surface-closure",
            "gate-c-conformance-security",
            "gate-d-reproducibility",
            "gate-e-promotion",
            "gate-runtime-boundary",
            "operator-surface",
            "policy-governance",
            "post-promotion-handoff",
            "readme-standards",
            "release-certification-automation",
        )
    }
    trusted["runner-policy"] = trusted["cli-smoke"]
    github = REPO_ROOT / ".github"
    workflows = github / "workflows"
    actions = github / "actions"
    pr = workflows / "readme-pr.yml"
    actual = {}
    for path in [*workflows.glob("*.y*ml"), *actions.rglob("action.y*ml")]:
        spec = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        jobs = spec["jobs"] if path.parent == workflows else {"composite": spec["runs"]}
        for name, job in jobs.items():
            for item in [job, *job.get("steps", [])]:
                ref = item.get("uses")
                if not ref or ref.startswith("./"):
                    continue
                if path == pr and item is job and name in trusted:
                    actual[name] = ref
                    continue
                assert re.fullmatch(r"[^@\s]+@[0-9a-f]{40}", ref), (path, name, ref)
    assert actual == trusted


def test_dependabot_tracks_actions_and_preserves_trusted_workflows() -> None:
    github = REPO_ROOT / ".github"
    config = yaml.safe_load((github / "dependabot.yml").read_text(encoding="utf-8"))
    (actions,) = (
        update
        for update in config["updates"]
        if update["package-ecosystem"] == "github-actions"
    )
    assert {"/", "/.github/actions/setup-ci"} <= set(actions["directories"])
    assert {"dependency-name": "tigrbl/tigrbl"} in actions["ignore"]
    assert actions["groups"] == {"github-actions": {"patterns": ["*"]}}


def test_pr_matrix_limits_and_ordering() -> None:
    jobs = yaml.safe_load(_workflow("readme-pr.yml"))["jobs"]
    for name in (
        "branch-coverage", "cli-smoke", "evidence-lanes", "gate-b-surface-closure",
        "gate-c-conformance-security", "gate-d-reproducibility", "operator-surface",
        "policy-governance",
    ):
        validators = yaml.safe_load(_workflow(name + ".yml"))["jobs"]
        strategies = [job["strategy"] for job in validators.values() if "strategy" in job]
        assert len(strategies) == (2 if name == "branch-coverage" else 1)
        for strategy in strategies:
            assert strategy["fail-fast"] is False
            assert strategy["max-parallel"] == (
                "${{ github.event_name == 'pull_request' && 2 || 256 }}"
            )
            if name in {"operator-surface", "gate-d-reproducibility"}:
                assert strategy["matrix"]["python-version"] == [
                    "3.11", "3.12", "3.13", "3.14", "3.15"
                ]
    for name, predecessors in {
        "gate-b-surface-closure": {"cli-smoke"},
        "gate-c-conformance-security": {"cli-smoke"},
        "gate-d-reproducibility": {"gate-b-surface-closure", "gate-c-conformance-security"},
        "policy-governance": {"evidence-lanes"},
        "operator-surface": {"policy-governance"},
    }.items():
        for variant in (name, "proposed-" + name):
            if variant in jobs:
                job = jobs[variant]
                assert predecessors | {"runner-policy"} <= set(job["needs"])
                assert "!cancelled() && needs.runner-policy.result == 'success'" in job["if"]


def test_untrusted_pr_gets_hosted_policy_result_without_api_access() -> None:
    policy = yaml.safe_load(_workflow("cli-smoke.yml"))["jobs"]["runner-policy"]
    assert policy["if"] == "inputs.policy_only && github.event_name == 'pull_request'"
    assert policy["runs-on"] == "ubuntu-24.04"
    assert policy["outputs"]["trusted"] == "${{ steps.verify.outputs.trusted || 'false' }}"
    (verify,) = policy["steps"]
    assert verify["id"] == "verify"
    assert verify["if"] == (
        "${{ github.event.pull_request.head.repo.full_name == github.repository && "
        "github.event.pull_request.base.ref == 'master' && !endsWith(github.actor, '[bot]') "
        "&& !endsWith(github.event.pull_request.user.login, '[bot]') }}"
    )
