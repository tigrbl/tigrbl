"""Effects belong to exact implementations. Unknown calls are opaque barriers."""
from tigrbl_core._spec.atom_effects import AtomEffects

OPAQUE = AtomEffects()


def effects_for(call):
    from .atoms.egress import linked

    if call is linked.shape:
        return AtomEffects(("temp", "result", "response_headers"),
                           ("temp", "response_headers"), False, fusible=True)
    if call is linked.finalize:
        return AtomEffects(("temp", "response_headers", "transport_response"),
                           ("temp", "transport_response"), False, fusible=True)
    return OPAQUE
