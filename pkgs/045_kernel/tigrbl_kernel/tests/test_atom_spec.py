from dataclasses import FrozenInstanceError

import pytest

from tigrbl_atoms.atoms.dispatch import op_resolve
from tigrbl_atoms.atoms.egress import linked
from tigrbl_atoms.effects import spec_for
from tigrbl_core._spec import AtomLifetime, AtomSpec
from tigrbl_kernel.atoms import _wrap_atom


def test_catalog_declarations_and_opaque_defaults():
    atom = op_resolve.INSTANCE
    assert atom.spec == AtomSpec(atom.name, atom.anchor)
    assert _wrap_atom(atom, anchor=atom.anchor).__tigrbl_atom_spec__.anchor == atom.anchor
    spec = spec_for(lambda ctx: None)
    assert spec.lifetime is AtomLifetime.INVOCATION
    assert spec.effects.performs_io and spec.effects.may_suspend
    assert not spec.compilation.inlineable
    with pytest.raises(FrozenInstanceError):
        spec.name = "unsafe"
    assert spec_for(linked.shape).compilation.inlineable


def test_selection_cannot_leak_into_rerouted_invocations():
    from types import SimpleNamespace

    temp = dict(program_id=3, webtransport_selection=SimpleNamespace(
        selector="/wt:a", program_id=3
    ))
    resolve = op_resolve._selected_index
    assert resolve(temp, "webtransport.jsonrpc", "/wt:a") == 3
    assert resolve(temp, "webtransport.jsonrpc", "/wt:b") is None
    assert resolve(temp, "http.jsonrpc", "/wt:a") is None
    temp["program_id"] = 2
    assert resolve(temp, "webtransport.jsonrpc", "/wt:a") is None


@pytest.mark.parametrize("prior", [False, True])
def test_fused_output_and_status_preserve_observable_state(prior):
    import asyncio
    from types import SimpleNamespace
    from tigrbl_kernel.atom_runs import compile_run

    def fresh():
        return SimpleNamespace(
            bag={}, status_code=201, result={"created": True},
            temp={"route": {"rpc_envelope": {"jsonrpc": "2.0", "id": 0}},
                  "egress": {"wire_payload": 0} if prior else {}},
        )

    expected, actual = fresh(), fresh()
    linked.shape(expected)
    linked.finalize(expected)
    run = compile_run((("shape", 0, ((linked.shape, False),)),
                       ("finalize", 0, ((linked.finalize, False),))), None, None)
    asyncio.run(run(actual))
    del actual.phase
    assert expected == actual
    assert actual.status_code == 200
    assert actual.transport_response["headers"] is not actual.response_headers


def test_http_identity_isolation_and_traceparent():
    from tigrbl_atoms.atoms.ingress.identity import prepare_transport_identity

    scope = {"type": "http"}
    one = prepare_transport_identity(scope)
    two = prepare_transport_identity(scope)
    assert one == two and one is not two
    assert len({one[k] for k in ("request_id", "correlation_id", "trace_id")}) == 3
    assert len(one["span_id"]) == 16
    trace = b"00-" + b"1"*32 + b"-" + b"2"*16 + b"-01"
    assert prepare_transport_identity({"type": "http", "headers": [
        (b"traceparent", trace)]})["trace_id"] == "1"*32
