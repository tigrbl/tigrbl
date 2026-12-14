"""Only exact catalog implementations can opt into kernel lowering."""

from tigrbl_core._spec.atom_effects import AtomEffects
from tigrbl_core._spec.atom_spec import AtomCompilationSpec, AtomSpec

OPAQUE = AtomEffects()


def spec_for(call, anchor="", name=""):
    from .atoms.egress import application, linked

    if call is application.http_shape:
        return AtomSpec(
            "application.http_shape",
            anchor or "EGRESS_SHAPE",
            requires=("dispatch.publish_selected",),
            provides=("application.frame", "egress.headers_apply"),
            compilation=AtomCompilationSpec(
                bindable=True, inlineable=True, lowering=application.lowering
            ),
        )

    if call is linked.shape or call is linked.finalize:
        shape = call is linked.shape
        fields = ("temp", "response_headers")
        inputs = fields + (("result",) if shape else ("transport_response",))
        outputs = fields if shape else ("temp", "transport_response")
        return AtomSpec(
            "egress." + call.__name__,
            anchor or ("EGRESS_SHAPE" if shape else "EGRESS_FINALIZE"),
            inputs,
            outputs,
            effects=AtomEffects(inputs, outputs, False, fusible=True),
            compilation=AtomCompilationSpec(
                bindable=True, inlineable=True, lowering=linked.lowering
            ),
        )
    return AtomSpec(name or getattr(call, "__name__", type(call).__name__), anchor)


def effects_for(call):
    return spec_for(call).effects
