from __future__ import annotations

import json
from pathlib import Path


FEATURE_ID = "feat:integration-test-registry-coverage-001"
REGISTRY_PATH = Path(__file__).resolve().parents[3] / ".ssot" / "registry.json"


def _load_registry() -> dict:
    return json.loads(REGISTRY_PATH.read_text(encoding="utf-8"))


def test_integration_registry_coverage_claim_has_t2_proof_links() -> None:
    registry = _load_registry()
    feature = next(row for row in registry["features"] if row["id"] == FEATURE_ID)
    claims = {
        row["id"]: row
        for row in registry["claims"]
        if FEATURE_ID in set(row.get("feature_ids", ()))
    }
    evidence = {row["id"]: row for row in registry["evidence"]}

    t2_claims = [row for row in claims.values() if row.get("tier") == "T2"]

    assert feature["implementation_status"] == "implemented"
    assert feature["plan"]["target_claim_tier"] == "T2"
    assert t2_claims
    for claim in t2_claims:
        assert claim.get("test_ids")
        assert claim.get("evidence_ids")
        assert all(evidence[eid]["status"] == "passed" for eid in claim["evidence_ids"])
