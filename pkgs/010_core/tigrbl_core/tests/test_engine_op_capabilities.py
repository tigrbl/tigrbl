import pytest
from tigrbl_core._spec import (
    EngineOpBinding,
    EngineOpCapability,
    EngineOpRequirement,
    EngineSpec,
    OpSpec,
)
from tigrbl_core._spec.engine_op_capabilities import require_engine_operation
from tigrbl_core._spec.registry import register_engine


def test_requirements_round_trip_and_require_exact_version_and_guarantees():
    requirement = EngineOpRequirement("example.pinned_read", "1.0.0", ("stable",))
    spec = OpSpec(target="custom", alias="read", engine_requirements=(requirement,))
    assert OpSpec.from_json(spec.to_json()).engine_requirements == (requirement,)
    assert (
        OpSpec.from_dict({"target": "custom", "alias": "read"}).engine_requirements
        == ()
    )
    with pytest.raises(ValueError, match="SemVer"):
        EngineOpRequirement("example.pinned_read", "1.0.0-01")

    def handler():
        return "pinned"

    for version, guarantees in (("2.0.0", ("stable",)), ("1.0.0", ())):
        binding = EngineOpBinding(
            EngineOpCapability(requirement.capability_id, version, guarantees), handler
        )
        with pytest.raises(ValueError, match="found 0"):
            require_engine_operation((binding,), requirement)

    offer = EngineOpCapability(
        requirement.capability_id, "1.0.0", ("stable", "bounded")
    )
    binding = EngineOpBinding(offer, handler)
    assert require_engine_operation((binding,), requirement)() == "pinned"
    with pytest.raises(ValueError, match="found 2"):
        require_engine_operation((binding, binding), requirement)


def test_typed_discovery_uses_registry_without_making_a_session():
    class Registration:
        def capabilities(self, *, spec, mapping):
            return {
                "read_only_enforced": True,
                "isolation_levels": {"snapshot"},
                "extra": 4,
            }

        def build(self, **kwargs):
            pytest.fail("capability discovery must not build the engine")

        def operation_bindings(self, *, spec, table):
            return (object(),)

    register_engine("ltap_test_discovery", Registration())
    engine = EngineSpec(kind="ltap_test_discovery")
    assert engine.capabilities().read_only_enforced
    assert engine.capabilities().isolation_levels == ("snapshot",)
    assert engine.supports()["extra"] == 4
    with pytest.raises(TypeError, match="Invalid provider operation binding"):
        engine.operation_bindings(table="orders")
