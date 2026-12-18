#!/usr/bin/env bash
set -euo pipefail
[[ "$PACKAGE" =~ ^[A-Za-z0-9][A-Za-z0-9_.-]*$ && "$PACKAGE" != all ]]
plan="$RUNNER_TEMP/plan.json"
reviewed=".release-plans/${BRANCH#fxxx/}.json"
git config user.name 'github-actions[bot]'
git config user.email '41898282+github-actions[bot]@users.noreply.github.com'
git switch -c "$BRANCH"
release() { python tools/release/release_automation.py "$@"; }
ssot() { uv run --no-project --with ssot-registry==0.2.26 ssot "$@"; }
release bump --semver "$BUMP" --packages "$PACKAGE" --summary "$plan" --write
jq -e '.python | length == 1 and .[0].version != .[0].old_version' "$plan"
directory=$(dirname "$(jq -r '.python[0].path' "$plan")")
release validate-release-targets --summary "$plan" --pypi
release refresh-lockfiles --summary "$plan"
uv run --no-project --with readme-standards==0.1.3 readme-standards render --root "$directory" --all --write
uv run --no-project --with pytest python -m pytest --noconftest -q tools/release/tests/test_module_release_versions.py
uv build "$directory" --out-dir "$RUNNER_TEMP/dist"
python -m tools.release.verify_versions "$directory/pyproject.toml" "$RUNNER_TEMP/dist"
python tools/release/verify_distribution_closure.py "$RUNNER_TEMP/dist"
git add -u -- "$directory" uv.lock
git commit -m "Prepare $PACKAGE $(jq -r '.python[0].version' "$plan")"
prepared=$(git rev-parse HEAD)
release seal-plan --summary "$plan" --output "$reviewed"
closure() {
  uv run --no-project --with ssot-registry==0.2.26 python tools/release/ssot_release_closure.py \
    --summary "$plan" --prepared-commit "$prepared" "$@"
}
closure --write > "$RUNNER_TEMP/closure.json"
id=$(jq -er '.release_id' "$RUNNER_TEMP/closure.json")
ssot validate . --write-report
ssot registry sync-statuses . --dry-run
ssot registry sync-statuses .
ssot release certify . --release-id "$id" --write-report
ssot release promote . --release-id "$id"
ssot release publish . --release-id "$id"
ssot registry sync-statuses .
ssot validate . --write-report
ssot registry export . --format json --output .ssot/exports/registry-current.json
ssot graph export . --format json --output .ssot/exports/graph-current.json
closure --require-published
git add -- .ssot "$reviewed"
git commit -m "Seal $reviewed and record $id"
release verify-reviewed-plan --plan "$reviewed" --reviewed-commit "$(git rev-parse HEAD)" --summary "$RUNNER_TEMP/verified.json"
