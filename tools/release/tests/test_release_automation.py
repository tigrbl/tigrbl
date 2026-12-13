from __future__ import annotations

import json
import subprocess
import urllib.error
from contextlib import nullcontext
from pathlib import Path

import pytest

from tools.release import release_automation
from tools.release.release_automation import (
    Version,
    build_plan,
    ensure_allowed_target_version,
    matrix_output,
)


@pytest.fixture
def reviewed_release(tmp_path, monkeypatch):
    # A caller's Git environment takes precedence over the fixture's cwd.
    for name in ("GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_COMMON_DIR"):
        monkeypatch.delenv(name, raising=False)

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=tmp_path, text=True).strip()

    monkeypatch.setattr(release_automation, "ROOT", tmp_path.resolve())
    git("init", "-b", "master")
    git("config", "user.name", "Release Tests")
    git("config", "user.email", "release@example.invalid")
    manifest = tmp_path / "pkgs/01_core/example/pyproject.toml"
    manifest.parent.mkdir(parents=True)
    manifest.write_text('[project]\nname = "example"\nversion = "0.4.5.dev1"\n')
    git("add", ".")
    git("commit", "-m", "Initial source")
    git("switch", "-c", "release/example")
    plan = build_plan("dev", write_changes=True, packages="example")
    git("commit", "-am", "Prepare exact version")
    prepared = git("rev-parse", "HEAD")
    original = tmp_path / "untracked-original.json"
    original.write_text(json.dumps(plan))
    sealed = tmp_path / ".release-plans/example.json"
    release_automation.seal_plan(original, sealed)
    registry = tmp_path / ".ssot/registry.json"
    registry.parent.mkdir()
    registry.write_text("{}")
    git("add", ".release-plans", ".ssot")
    git("commit", "-m", "Add reviewed release proof")
    git("switch", "master")
    git("merge", "--squash", "release/example")
    git("commit", "-m", "Review prepared release")
    return git, prepared, sealed, plan


def test_reviewed_plan_accepts_squashed_preparation(tmp_path, reviewed_release):
    git, prepared, sealed, plan = reviewed_release
    reviewed = git("rev-parse", "HEAD")
    output = tmp_path / "verified.json"

    assert reviewed != prepared
    assert release_automation.verify_reviewed_plan(
        sealed, reviewed_commit=reviewed, output=output
    ) == prepared
    assert json.loads(output.read_text()) == plan
    assert git("status", "--porcelain", "--untracked-files=no") == ""


def test_reviewed_plan_rejects_unapproved_commit_and_source_drift(
    tmp_path, reviewed_release
):
    git, prepared, sealed, _ = reviewed_release
    output = tmp_path / "verified.json"
    with pytest.raises(ValueError, match="reviewed release commit"):
        release_automation.verify_reviewed_plan(
            sealed, reviewed_commit=prepared, output=output
        )

    (tmp_path / "README.md").write_text("Changed source")
    git("add", "README.md")
    git("commit", "-m", "Change prepared source")
    with pytest.raises(ValueError, match="prepared source tree"):
        release_automation.verify_reviewed_plan(
            sealed, reviewed_commit=git("rev-parse", "HEAD"), output=output
        )
    assert not output.exists()


def test_reviewed_plan_rejects_modified_targets(tmp_path, reviewed_release):
    git, _, sealed, _ = reviewed_release
    reviewed = json.loads(sealed.read_text())
    reviewed["pypi"] = []
    sealed.write_text(json.dumps(reviewed))
    git("commit", "-am", "Change release targets")
    with pytest.raises(ValueError, match="exact prepared manifests and targets"):
        release_automation.verify_reviewed_plan(
            sealed,
            reviewed_commit=git("rev-parse", "HEAD"),
            output=tmp_path / "verified.json",
        )


def test_python_patch_bump_always_targets_dev_release() -> None:
    assert str(Version.parse("0.3.19.dev1").bump("patch")) == "0.3.19.dev2"
    assert str(Version.parse("0.3.19").bump("patch")) == "0.3.20.dev1"


def test_python_finalize_converts_dev_to_release() -> None:
    assert str(Version.parse("0.3.19.dev1").bump("finalize")) == "0.3.19"


def test_python_bump_named_actions_map_to_expected_behavior() -> None:
    assert str(Version.parse("0.3.19").bump("minor")) == "0.4.0.dev1"
    assert str(Version.parse("0.3.19").bump("patch")) == "0.3.20.dev1"
    assert str(Version.parse("0.3.19").bump("dev")) == "0.3.20.dev1"
    assert str(Version.parse("0.3.19.dev1").bump("dev")) == "0.3.19.dev2"
    assert str(Version.parse("0.3.19").bump("x")) == "0.4.0.dev1"
    assert str(Version.parse("0.3.19").bump("y")) == "0.3.20.dev1"
    assert str(Version.parse("0.3.19").bump("z")) == "0.3.20.dev1"
    assert str(Version.parse("0.3.19.dev1").bump("z")) == "0.3.19.dev2"


def test_legacy_aliases_map_to_named_actions() -> None:
    assert str(Version.parse("0.3.19").bump("y")) == str(Version.parse("0.3.19").bump("patch"))
    assert str(Version.parse("0.3.19").bump("x")) == str(Version.parse("0.3.19").bump("minor"))
    assert str(Version.parse("0.3.19").bump("z")) == str(Version.parse("0.3.19").bump("dev"))


def test_w_major_bump_is_rejected() -> None:
    with pytest.raises(ValueError, match="disallowed"):
        Version.parse("0.3.19").bump("w")


def test_finalize_keeps_already_stable_versions() -> None:
    assert str(Version.parse("0.3.19").bump("finalize")) == "0.3.19"


def test_release_plan_uses_required_github_tag_shape(monkeypatch) -> None:
    # Tag formatting is independent of local-only example project versions.
    monkeypatch.setattr(release_automation, "python_projects", lambda: [
        {"name": "tigrbl", "version": "0.4.5.dev4", "path": "tigrbl.toml"},
        {"name": "tigrbl-migrations", "version": "0.4.5.dev4", "path": "migrations.toml"},
    ])
    plan = build_plan("patch", write_changes=False)
    tags = [release["tag"] for release in plan["github_releases"]]
    tigrbl_release = next(
        release for release in plan["python"] if release["name"] == "tigrbl"
    )
    assert f"tigrbl=={tigrbl_release['version']}" in tags
    assert all("==" in tag for tag in tags)


def test_release_plan_can_select_one_python_package() -> None:
    plan = build_plan("patch", write_changes=False, packages="tigrbl")

    assert [release["name"] for release in plan["python"]] == ["tigrbl"]
    assert [release["name"] for release in plan["pypi"]] == ["tigrbl"]
    assert "crates" not in plan
    assert "crate_publish_order" not in plan
    assert [release["tag"] for release in plan["github_releases"]] == [
        f"tigrbl=={plan['python'][0]['version']}"
    ]
    assert plan["package_selection"] == ["tigrbl"]


def test_finalize_all_excludes_packages_marked_unpublishable() -> None:
    plan = build_plan("finalize", write_changes=False, packages="all")

    names = {release["name"] for release in plan["python"]}
    assert "tigrbl" in names
    assert "tigrbl-examples" in names
    assert "tigrbl-equivalence-contracts" not in names
    assert "tigrbl-mcp" in {release["name"] for release in plan["pypi"]}


def test_selected_release_ignores_unselected_local_versions(monkeypatch) -> None:
    projects = [
        {"name": "tigrbl-migrations", "version": "0.4.5.dev4", "path": "selected.toml"},
        {"name": "local-demo", "version": "0.0.0+local", "path": "demo.toml"},
        {"name": "experimental", "version": "0.1.0", "path": "experimental.toml"},
    ]
    monkeypatch.setattr(release_automation, "python_projects", lambda: projects)
    plan = build_plan("dev", write_changes=False, packages="tigrbl-migrations")
    assert [(row["name"], row["version"]) for row in plan["pypi"]] == [
        ("tigrbl-migrations", "0.4.5.dev5")
    ]
    assert plan["changed_files"] == []
    with pytest.raises(ValueError, match="unsupported version"):
        build_plan("dev", write_changes=False, packages="local-demo")
    with pytest.raises(ValueError, match="below the required floor"):
        build_plan("dev", write_changes=False, packages="experimental")


def test_release_plan_can_select_package_subset() -> None:
    plan = build_plan(
        "patch",
        write_changes=False,
        packages="tigrbl",
    )

    assert [release["name"] for release in plan["python"]] == ["tigrbl"]
    assert "crates" not in plan
    assert "crate_publish_order" not in plan
    assert plan["package_selection"] == [
        "tigrbl",
    ]


def test_release_plan_includes_webtransport_in_pypi_publish() -> None:
    plan = build_plan(
        "patch",
        write_changes=False,
        packages="tigrbl-ops-webtransport",
    )

    assert [release["name"] for release in plan["python"]] == [
        "tigrbl-ops-webtransport"
    ]
    assert [release["tag"] for release in plan["github_releases"]] == [
        f"tigrbl-ops-webtransport=={plan['python'][0]['version']}"
    ]
    assert [release["name"] for release in plan["pypi"]] == [
        "tigrbl-ops-webtransport"
    ]
    assert plan["pypi_skipped"] == []


def test_release_matrices_include_webtransport_in_pypi_build(
    tmp_path: Path,
) -> None:
    plan = build_plan(
        "patch",
        write_changes=False,
        packages="tigrbl-ops-webtransport",
    )
    summary = tmp_path / "release-plan.json"
    output = tmp_path / "github-output.txt"
    summary.write_text(json.dumps(plan), encoding="utf-8")

    matrix_output(summary, python_versions="3.12", output=output)

    values = dict(line.split("=", 1) for line in output.read_text().splitlines())
    validation_matrix = json.loads(values["python_validation_matrix"])
    build_matrix = json.loads(values["python_build_matrix"])
    assert values["has_python"] == "true"
    assert values["has_pypi"] == "true"
    assert validation_matrix["include"][0]["package"] == "tigrbl-ops-webtransport"
    assert build_matrix["include"][0]["package"] == "tigrbl-ops-webtransport"


def test_unknown_package_selection_fails() -> None:
    with pytest.raises(ValueError, match="unknown package"):
        build_plan("patch", write_changes=False, packages="does-not-exist")


def test_release_plan_rejects_downversioning() -> None:
    with pytest.raises(ValueError, match="downversion"):
        ensure_allowed_target_version("tigrbl", "0.4.0.dev2", "0.4.0.dev1")


def test_release_plan_rejects_versions_below_floor() -> None:
    with pytest.raises(ValueError, match="below the required floor"):
        ensure_allowed_target_version("tigrbl", "0.3.20.dev1", "0.3.20.dev2")


def test_create_github_releases_marks_dev_tags_as_prereleases(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "release-plan.json"
    summary.write_text(
        json.dumps(
            {
                "semver": "patch",
                "prerelease": False,
                "github_releases": [
                    {
                        "name": "tigrbl",
                        "kind": "pypi",
                        "path": "pkgs/tigrbl/pyproject.toml",
                        "version": "0.3.20.dev1",
                        "tag": "tigrbl==0.3.20.dev1",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    requests = []

    def fake_urlopen(request, timeout):
        requests.append(request)
        if request.get_method() == "GET":
            raise urllib.error.HTTPError(request.full_url, 404, "missing", {}, None)
        return nullcontext()

    monkeypatch.setenv("GH_TOKEN", "test")
    monkeypatch.setenv("GITHUB_REPOSITORY", "owner/repo")
    monkeypatch.setattr(release_automation.urllib.request, "urlopen", fake_urlopen)
    monkeypatch.setattr(release_automation, "ensure_git_identity", lambda: None)
    monkeypatch.setattr(release_automation, "git_output", lambda args: "deadbeef")
    monkeypatch.setattr(release_automation, "run", lambda args: None)
    monkeypatch.setattr(
        release_automation.subprocess, "run",
        lambda args, **kwargs: subprocess.CompletedProcess(args, 1),
    )
    release_automation.create_github_releases(summary)
    lookup, create = requests
    assert lookup.full_url.endswith("/owner/repo/releases/tags/tigrbl%3D%3D0.3.20.dev1")
    assert create.get_method() == "POST"
    assert create.full_url == "https://api.github.com/repos/owner/repo/releases"
    payload = json.loads(create.data)
    assert payload["prerelease"] is True
    assert payload["target_commitish"] == "deadbeef"
    assert payload["tag_name"] == "tigrbl==0.3.20.dev1"


def test_create_github_releases_rejects_existing_release(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "release-plan.json"
    summary.write_text(
        json.dumps(
            {
                "semver": "patch",
                "prerelease": True,
                "github_releases": [
                    {
                        "name": "tigrbl",
                        "kind": "pypi",
                        "path": "pkgs/tigrbl/pyproject.toml",
                        "version": "0.4.0.dev1",
                        "tag": "tigrbl==0.4.0.dev1",
                    }
                ],
            }
        ),
        encoding="utf-8",
    )

    class _Completed:
        def __init__(self, returncode: int) -> None:
            self.returncode = returncode

    def fake_subprocess_run(args: list[str], **kwargs) -> _Completed:
        if args[:2] == ["git", "rev-parse"]:
            return _Completed(1)
        if args[:2] == ["git", "config"]:
            return _Completed(0)
        return _Completed(0)

    monkeypatch.setattr(release_automation, "ensure_git_identity", lambda: None)
    monkeypatch.setattr(release_automation, "git_output", lambda args: "deadbeef")
    monkeypatch.setattr(release_automation, "run", lambda args, **kwargs: None)
    monkeypatch.setattr(release_automation.subprocess, "run", fake_subprocess_run)

    monkeypatch.setattr(release_automation, "github_release_exists", lambda tag: True)
    with pytest.raises(RuntimeError, match="already exists"):
        release_automation.create_github_releases(summary)


def test_validate_release_targets_rejects_existing_pypi_version(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    summary = tmp_path / "release-plan.json"
    summary.write_text(
        json.dumps(
            {
                "python": [{"name": "tigrbl", "version": "0.4.0.dev1"}],
                "github_releases": [],
            }
        ),
        encoding="utf-8",
    )

    monkeypatch.setattr(release_automation, "url_exists", lambda url: True)

    with pytest.raises(SystemExit):
        release_automation.validate_release_targets(
            summary,
            github=False,
            pypi=True,
        )


def test_standalone_release_refreshes_its_lock_and_builds_by_path(tmp_path, monkeypatch) -> None:
    plan = build_plan("dev", packages="tigrbl_engine_snowflake", write_changes=False)
    summary = tmp_path / "release-plan.json"
    summary.write_text(json.dumps(plan), encoding="utf-8")
    commands = []
    monkeypatch.setattr(release_automation, "run", commands.append)

    release_automation.refresh_lockfiles(summary)
    release_automation.build_pypi_packages(summary, out_dir="dist")

    snowflake = "pkgs/090_engines/tigrbl_engine_snowflake"
    assert commands == [
        ["uv", "lock"],
        ["uv", "lock", "--project", snowflake],
        ["uv", "build", snowflake, "--out-dir", "dist"],
    ]


def test_github_release_lookup_fails_closed(monkeypatch):
    def forbidden(path):
        raise urllib.error.HTTPError(path, 403, "denied", {}, None)

    monkeypatch.setattr(release_automation, "github_release_request", forbidden)
    with pytest.raises(urllib.error.HTTPError):
        release_automation.github_release_exists("project==1.0")


def test_pypi_only_skips_github(tmp_path, monkeypatch):
    plan = tmp_path / "plan.json"
    plan.write_text(
        json.dumps(
            {
                "python": [{"name": "pkg", "version": "1.0"}],
                "github_releases": [{"tag": "pkg==1.0"}],
            }
        )
    )
    monkeypatch.setattr(release_automation, "github_release_exists", pytest.fail)
    monkeypatch.setattr(release_automation, "url_exists", lambda url: False)
    release_automation.validate_release_targets(plan, github=False, pypi=True)


def test_declared_preserves_first_release_version():
    assert str(Version.parse("0.4.0.dev1").bump("declared")) == "0.4.0.dev1"
    assert str(Version.parse("0.4.7").bump("declared")) == "0.4.7"


def test_retired_distributions_cannot_be_selected_for_release(tmp_path, monkeypatch):
    monkeypatch.setattr(release_automation, "ROOT", tmp_path)
    for layer, name in (
        ("014_framing", "active"),
        ("990_deprecated_unpublished", "never-published"),
        ("999_deprecated_dead", "retired"),
    ):
        folder = tmp_path / "pkgs" / layer / name
        folder.mkdir(parents=True)
        (folder / "pyproject.toml").write_text(
            f'[project]\nname = "{name}"\nversion = "0.4.7"\n', encoding="utf-8"
        )
    plan = build_plan("declared", write_changes=False)
    assert [item["name"] for item in plan["pypi"]] == ["active"]
    for name in ("never-published", "retired"):
        with pytest.raises(ValueError):
            build_plan("declared", write_changes=False, packages=name)
