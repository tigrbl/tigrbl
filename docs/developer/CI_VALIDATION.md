# CI Validation

The current certification program uses policy validators, evidence-lane workflows, gate-specific validators/workflows, and a dedicated post-promotion handoff validator.

CI is non-authoritative. `tools/ci/` scripts are validation and fail-closed guardrails over SSOT-backed state in `.ssot/registry.json`, `.ssot/adr/`, and `.ssot/specs/`; they do not define claims, features, gates, boundaries, releases, ADRs, or specs. The authority rule is governed by `.ssot/adr/ADR-1060-docs-ci-non-authoritative-projections.yaml` and `.ssot/specs/SPEC-1002-docs-ci-projection-authority-contract.yaml`.

The SSOT authority, test alignment, and gate synchronization migration is governed by `.ssot/adr/ADR-1082-ssot-authority-test-gate-status-sync.yaml`, `.ssot/specs/SPEC-2084-tool-test-evidence-gate-taxonomy.yaml`, and `.ssot/specs/SPEC-2085-boundary-test-selection-status-sync.yaml`.

## Tool roles

- Validators check SSOT invariants and fail closed when registry, docs, CI, or evidence projections drift.
- Test runners execute runtime or governance tests and produce machine-readable result artifacts.
- Evidence tools collect or validate proof artifacts and keep evidence links resolvable.
- Gate evaluators aggregate SSOT claims and evidence into release-decision status.
- Projection tools generate or verify docs, CSVs, manifests, and release bundles from SSOT-backed state.

Tools are not tests unless they are registered as SSOT test entities for a specific invariant. Tests are not gates. Gates are not features. Gate status is derived from SSOT claims and evidence.

## Validation scripts

- `tools/ci/validate_package_layout.py`
- `tools/ci/validate_doc_pointers.py`
- `tools/ci/validate_authoring_bcp_docs.py`
- `tools/ci/validate_equivalence_docs.py`
- `tools/ci/validate_equivalence_runtime_contracts.py`
- `tools/ci/validate_root_clutter.py`
- `tools/ci/validate_path_lengths.py`
- `tools/ci/lint_claim_language.py`
- `tools/ci/validate_boundary_freeze_manifest.py`
- `tools/ci/enforce_boundary_freeze_diff.py`
- `tools/ci/lint_release_note_claims.py`
- `tools/ci/validate_evidence_registry.py`
- `tools/ci/validate_evidence_bundles.py`
- `tools/ci/validate_certification_tree.py`
- `tools/ci/validate_ssot_authority_model.py`
- `tools/ci/validate_declared_surface.py`
- `tools/ci/validate_tigrcorn_operator_surface.py`
- `tools/ci/validate_tigrcorn_hardening.py`
- `tools/ci/validate_claim_lifecycle.py`
- `tools/ci/validate_gate_b_surface_closure.py`
- `tools/ci/validate_gate_c_conformance_security.py`
- `tools/ci/validate_gate_d_reproducibility.py`
- `tools/ci/validate_gate_e_promotion.py`
- `tools/ci/validate_post_promotion_handoff.py`
- `tools/ci/generate_boundary_freeze_manifest.py`

## What is enforced

- package layout matches the normalized workspace policy
- package-local Markdown does not bypass the governed docs tree
- required pointer documents exist and resolve to live files or directories
- authoring BCP docs stay present, explicit, linked, rationale-backed, protocol-aware for stream/SSE/WebSocket/WebTransport surfaces, and protected from application-facing README code examples that teach FastAPI, Starlette, Flask, raw SQLAlchemy column authoring, or direct DB/session transaction calls as normal Tigrbl style
- equivalence-guide generated blocks stay synchronized with live facade exports, binding/framing support, WebTransport lane metadata, engine plugin package metadata, datatype lowering, reflection hints, and built-in table-profile definitions
- local equivalence runtime contracts under `pkgs/170_examples/equivalence_contracts` execute and certify the parity or projection claims they declare
- root clutter and generated artifact directories are rejected
- file names, directory names, and repository-relative paths stay within the governed limits
- claim wording outside governance/conformance records does not overstate current release status
- the Gate A freeze manifest matches the current frozen boundary and claim-control documents
- boundary-doc changes cannot land without synchronized claim-registry and freeze-artifact updates
- release-note files must declare governed claim IDs
- every SSOT claim row maps to existing SSOT tests and evidence with resolvable paths
- dev/release bundle structures contain the required governed files and directories
- the certification authority tree keeps the four-state truth model and authority-reset exit criteria machine-checked
- the SSOT authority model keeps features, tests, claims, evidence, docs projections, and gate aggregation links synchronized
- the declared-surface checkpoint stays documented and synchronized with the policy workflow
- the Tigrcorn operator surface stays documented, example-backed, and fail-closed for interop/benchmark certification claims
- the Tigrcorn hardening package stays documented, profile-backed, and fail-closed for negative-certification claims
- the Claim lifecycle and release certification-bundle artifacts stay synchronized and machine-checked
- Gate E promotion output stays synchronized to the exact chosen dev build and the promoted stable release bundle
- the Post-promotion handoff keeps frozen release history separated from the active next-line bundle

## Workflows

### Policy governance

The workflow at `.github/workflows/policy-governance.yml` runs the validation suite on push, pull request, and manual dispatch.

### Operator surface

The workflow at `.github/workflows/operator-surface.yml` runs the operator-surface closure tests and docs parity checks.

### Push and release triggers

For code pushes to `master`, `trusted-python.yml` starts branch coverage, operator surface, CLI smoke, evidence lanes and Gates B through D. These seven reusable workflows also accept manual dispatch. Keep their push filters in the caller so each suite runs once.

Policy governance, Gate E, post-promotion handoff, README standards and the runtime boundary check have their own `master` push filters. The runtime boundary check runs only for matching paths.

Release certification runs through the PR workflow, manual dispatch or a published release. The separate manual package publisher pins the external PyPI action to a full commit SHA in `publish.yml`.

### CLI smoke

The workflow at `.github/workflows/cli-smoke.yml` runs the CLI command smoke tests and the supported-server compatibility smoke tests.

On pushes to `master`, Python 3.11 runs the standalone CLI checks without an editable typing install and checks release versions. Gate B runs both CLI files on Python 3.11 through 3.15. Pull requests and manual CLI runs retain all five versions.

### Evidence lanes

On pushes to `master`, only `next-target-datatypes` runs in the evidence matrix. Gates B and C cover the surface, specification and security files with `--noconftest`. Policy governance checks the evidence registry. Gate D builds the clean-room package and verifies the installed package. The [evidence index](../conformance/dev/0.3.18.dev1/EVIDENCE_INDEX.md) maps each lane to its jobs.

Pull requests retain the registry, clean-room and datatype checks. A manual run of `.github/workflows/evidence-lanes.yml` includes the datatype checks and all of the following lanes.

- unit
- integration
- spec conformance
- security / negative
- docs UI smoke
- CLI smoke
- operator-surface smoke
- server compatibility smoke
- clean-room package tests

### Gate B surface closure

The workflow at `.github/workflows/gate-b-surface-closure.yml` reruns the docs UI, operator-surface, and CLI proof slices together and applies `tools/ci/validate_gate_b_surface_closure.py`.

### Gate C conformance/security

The workflow at `.github/workflows/gate-c-conformance-security.yml` reruns the retained spec/security proof slice and applies `tools/ci/validate_gate_c_conformance_security.py`.

### Gate D reproducibility

The workflow at `.github/workflows/gate-d-reproducibility.yml` reruns the clean-room package and installed-package proof slice and applies `tools/ci/validate_gate_d_reproducibility.py`.

### Gate E promotion

The workflow at `.github/workflows/gate-e-promotion.yml` validates the promoted stable release bundle and frozen stable documentation pointers via `tools/ci/validate_gate_e_promotion.py`.

### Post-promotion handoff

The workflow at `.github/workflows/post-promotion-handoff.yml` validates the handoff boundary, active next-line versioning, next-target planning docs, and archived WIP state via `tools/ci/validate_post_promotion_handoff.py`.
