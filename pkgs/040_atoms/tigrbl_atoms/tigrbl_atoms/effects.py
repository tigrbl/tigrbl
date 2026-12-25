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


def context_binding(call, suspend, transport_kind):
    """Only trusted, result-free atoms may consume the native field layout."""
    from functools import partial
    from .atoms.egress import linked
    from .atoms.response import linked as response
    from .atoms.transport import sink_bind
    from .transport_kinds import TRANSPORT_KIND_REST

    if suspend:
        return response.publish_fields if call is response.publish else None
    if transport_kind == TRANSPORT_KIND_REST:
        if call is linked.shape:
            return linked.shape_fields
        if call is linked.finalize:
            return linked.finalize_fields
    if (
        type(call) is partial
        and call.func is sink_bind._run
        and len(call.args) == 1
        and call.args[0] is None
        and not call.keywords
    ):
        return sink_bind.bind_fields
    return None


def effects_for(call):
    return spec_for(call).effects


def http_projection_effects():
    """Effects in the private HTTP layout only. Public context views are observable."""
    from .atoms.ingress import ctx_init
    from .atoms.transport import sink_bind
    from .atoms.schema import collect_in

    def local(reads, writes):
        return AtomEffects(
            reads=reads,
            writes=writes,
            may_suspend=False,
            may_raise=False,
            performs_io=False,
            mutates_external_state=False,
            requires_ordering=False,
            fusible=True,
        )

    return {
        ("INGRESS_BEGIN", ctx_init._run): local((), ("ingress.clock",)),
        ("INGRESS_PARSE", sink_bind._run): local(("identity",), ("transport.sink",)),
        ("PRE_HANDLER", collect_in._run): local(("opview",), ("schema_in",)),
    }
