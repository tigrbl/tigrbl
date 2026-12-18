# Preparing a package release

For one package, dispatch **Prepare package release** on master with the exact
manifest name and bump type. Use `stable-patch` for a stable patch, `dev` for
development builds, and `finalize` to release a development version. The workflow
updates the selected manifest, badge and lockfile, tests the artifacts, seals the
plan and records SSOT closure on a new branch. Open the review link in the job
summary. If a repository-scoped `RELEASE_PR_TOKEN` with permission to create
pull requests is configured, the job opens a draft PR automatically. Review and
merge before dispatching Publish Packages. No package is uploaded during preparation.

For coordinated releases, review internal dependency floors together before
refreshing lockfiles. Keep module versions derived from the installed distribution
with `from importlib.metadata import version as _distribution_version` and
`__version__ = _distribution_version("distribution_name")`. Reinstall after
editing a manifest. CI compares wheel and sdist metadata with the manifest,
checks runtime versions in isolated installs and downloads both files from PyPI
to verify their SHA-256 digests against the tested artifacts.

Prepare version changes and the associated SSOT closure on a normal branch from
current `master`. Open one release PR for the exact approved package list. Use
explicit package names for a reviewed batch.

```bash
uv run --no-project --python 3.12 python tools/release/release_automation.py bump \
  --semver dev --packages "$PACKAGES" --summary "$PLAN" --write
uv run --no-project --python 3.12 python tools/release/release_automation.py \
  refresh-lockfiles --summary "$PLAN"
uv run --no-project --python 3.12 --with readme-standards==0.1.3 \
  readme-standards render --root . --all --write
```

Set `PLAN` to a scratch JSON path outside the checkout. Review the exact versions,
selected targets, README changes, and lockfile. Then commit those files on the
release branch. Seal the plan and prepare its SSOT closure before opening the PR.

```bash
PREPARED_COMMIT="$(git rev-parse HEAD)"
uv run --no-project --python 3.12 python tools/release/release_automation.py \
  seal-plan --summary "$PLAN" --output "$REVIEWED_PLAN"
uv run --no-project --python 3.12 --with ssot-registry==0.2.26 \
  python tools/release/ssot_release_closure.py \
  --summary "$PLAN" --prepared-commit "$PREPARED_COMMIT" --write
uv run --no-project --python 3.12 --with ssot-registry==0.2.26 ssot validate . --write-report
uv run --no-project --python 3.12 --with ssot-registry==0.2.26 ssot registry sync-statuses .
```

Set `REVIEWED_PLAN` to a unique `.release-plans/<release>.json` path. Use the
`release_id` emitted by the SSOT command as `RELEASE_ID`, then run the existing
registry lifecycle commands.

```bash
ssot() { uv run --no-project --python 3.12 --with ssot-registry==0.2.26 ssot "$@"; }
ssot release certify . --release-id "$RELEASE_ID" --write-report
ssot release promote . --release-id "$RELEASE_ID"
ssot release publish . --release-id "$RELEASE_ID"
ssot registry sync-statuses .
ssot validate . --write-report
ssot registry export . --format json --output .ssot/exports/registry-current.json
ssot graph export . --format json --output .ssot/exports/graph-current.json
```

Commit the sealed plan and SSOT changes on the release branch. After normal PR
checks and review pass and the release PR merges, dispatch the existing
`publish.yml` on `master`. Pass the reviewed plan path, the full merged master
SHA under `reviewed_commit`, and the authorized `gh` and `pypi` target flags.
The SSOT status records the registry's closure. Package publication proof comes
from the resulting repository or PyPI artifact checks.

The publish workflow rechecks the source tree, exact manifest versions, publish
targets, and SSOT closure before building. The source seal accommodates a squash
merge. If unrelated source changes reach master before release, update the
release branch, regenerate the seal and closure, and repeat review.
